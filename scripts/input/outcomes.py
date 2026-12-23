from scripts.input.utils import read_labels
from scripts.input.spells.return_spell_info import InflowsIntoUnemployment
import polars as pl
import os

eval_window=("2021m1", "2025m1")
outcome_window=12
input_dir = os.path.join(os.getcwd(), "data", "raw", "seco")
output_dir = os.path.join(os.getcwd(), "data", "processed")
plasta_master_file = "stes_202101-202601.csv"
plasta_ind_occ_files = "berufe_202101-202601.csv"

def fetch_or_generate_outflow_into_employment_outcomes(month_in_ue_spell:int) -> pl.DataFrame:
    OUTFLOW_REASONS = [
        "vermittelt durch RAV",
        "selber Stelle gefunden",
        "vermittelt durch private AV",
        "anderer Grund (wenn Stelle gefunden)",
        "vermittelt private AV mit RAV",
        "Leistungsimport selber Stelle in der CH gefunden",
        "Leistungsimport vermittelt durch RAV",
        "Leistungsexport Stelle im Ausland gefunden"
    ]

    def fetch(month_in_ue_spell:int=month_in_ue_spell) -> pl.DataFrame:
        path = os.path.join(output_dir, "outflow_outcomes.csv")
        if os.path.exists(path):
            return pl.scan_csv(path).filter(pl.col("month_in_ue_spell")==month_in_ue_spell).drop("month_in_ue_spell").collect()
        else:
            generate()

    def generate():
        inflows = (
            InflowsIntoUnemployment(eval_window=eval_window)
            .return_selected_inflows()
            .select("spell_id_ue", "pid", "inflow_month_ue", "outflow_month_ue", "month", "month_in_ue_spell")
            .group_by("spell_id_ue", "pid", "inflow_month_ue", "outflow_month_ue").all()
            .sort("spell_id_ue")
        )
        plasta_master_data = (
            pl.read_csv(os.path.join(input_dir, plasta_master_file), separator="\t", null_values=r"\N", schema_overrides={"monat":pl.Utf8})
            .select("persnr", "monat", "abmeldegrund")
            .rename({"persnr":"pid"})
            .with_columns(pl.date(pl.col("monat").str.slice(0,4), pl.col("monat").str.slice(4,2), 1).alias("month"))
            .drop("monat")
            .with_columns(pl.col("abmeldegrund").replace_strict(read_labels("abmeldegrund", "avam_stammdaten")).alias("deregistration_reason"))
            .drop("abmeldegrund")
            .sort("pid", "month")
            .group_by("pid", "month").agg(pl.col("deregistration_reason").implode())
        )

        outflow_into_employment_outcomes = inflows.join(plasta_master_data, left_on=["pid", "outflow_month_ue"], right_on=["pid", "month"], how="left")
        del plasta_master_data
        outflow_into_employment_outcomes = outflow_into_employment_outcomes.with_columns(
            pl.col("deregistration_reason").map_elements(lambda lst: max(set(i in OUTFLOW_REASONS for i in lst)), return_dtype=pl.Boolean)
            .alias("outflow_into_employment")
        ).drop("deregistration_reason")

        plasta_ind_occ_data = (
            pl.scan_csv(os.path.join(input_dir, plasta_ind_occ_files), null_values=r"\N", separator="\t", schema_overrides={"monat":pl.Utf8})
            .select("persnr", "monat", "isco5_gefundberuf")
            .rename({"persnr":"pid"})
            .filter(pl.col("isco5_gefundberuf")!=-1)
            .drop("isco5_gefundberuf")
            .with_columns(pl.date(pl.col("monat").str.slice(0,4), pl.col("monat").str.slice(4,2), 1).alias("month"))
            .drop("monat")
            .group_by("pid", "month").first()
            .with_columns(pl.lit(True).alias("has_found_occ"))
            .collect()
        )
        outflow_into_employment_outcomes = outflow_into_employment_outcomes.explode("month", "month_in_ue_spell")
        outflow_into_employment_outcomes = outflow_into_employment_outcomes.join(plasta_ind_occ_data, left_on=["pid", "month"], right_on=["pid", "month"], how="left")
        outflow_into_employment_outcomes = outflow_into_employment_outcomes.with_columns(pl.col("has_found_occ").fill_null(False).max().over("spell_id_ue").alias("has_found_occ"))
        outflow_into_employment_outcomes = outflow_into_employment_outcomes.with_columns(pl.when(pl.col("has_found_occ") | pl.col("outflow_into_employment")).then(True).otherwise(False).alias("outflow_into_employment"))
        outflow_into_employment_outcomes = outflow_into_employment_outcomes.drop("has_found_occ")

        outflow_into_employment_outcomes = outflow_into_employment_outcomes.with_columns(pl.col("month").dt.offset_by(f"{m}mo").alias(f"{m}mo_after") for m in range(1, outcome_window+1, 1))
        outflow_into_employment_outcomes = outflow_into_employment_outcomes.with_columns(pl.when((pl.col(f"{m}mo_after")>=pl.col("outflow_month_ue")) & (pl.col("outflow_into_employment")==True)).then(True).otherwise(False).alias(f"outflow_into_empl_{m}mo_after") for m in range(1, outcome_window+1, 1))
        outflow_into_employment_outcomes = outflow_into_employment_outcomes.with_columns(pl.when((pl.col(f"{m}mo_after")>=pl.col("outflow_month_ue")) & (pl.col("outflow_into_employment")==True)).then(True).otherwise(False).alias(f"outflow_other_{m}mo_after") for m in range(1, outcome_window+1, 1))
        outflow_into_employment_outcomes = outflow_into_employment_outcomes.with_columns(pl.when((pl.col(f"{m}mo_after")>=pl.col("outflow_month_ue"))).then(True).otherwise(False).alias(f"outflow{m}mo_after") for m in range(1, outcome_window+1, 1))

        outflow_into_employment_outcomes = outflow_into_employment_outcomes.drop("pid", "outflow_into_employment")
        outflow_into_employment_outcomes = outflow_into_employment_outcomes.drop([f"{m}mo_after" for m in range(1,outcome_window+1,1)])
        outflow_into_employment_outcomes = outflow_into_employment_outcomes.drop("inflow_month_ue", "outflow_month_ue", "month")

        os.makedirs(output_dir, exist_ok=True)
        outflow_into_employment_outcomes.write_csv(os.path.join(output_dir, "outflow_outcomes.csv"))

    return fetch()

def fetch_or_generate_ui_outcomes():
    def fetch(month_in_ue_spell=month_in_ue_spell)
