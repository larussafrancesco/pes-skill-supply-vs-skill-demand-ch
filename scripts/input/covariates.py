import polars as pl
import os
from datetime import datetime
from scripts.input.spells.return_spell_info import InflowsIntoUnemployment
from typing import Tuple
from scripts.input.utils import inflation_adjustment

eval_window=("2021m1", "2025m12")
input_dir = os.path.join(os.getcwd(), "data", "raw", "seco")
output_dir = os.path.join(os.getcwd(), "data", "processed")

plasta_master_file = "stes_202101-202601.csv"
asal_master_file = "asal_202101-202601.csv"
consultation_file = "termine_202101-202601.csv"
ind_occ_file = "berufe_202101-202601.csv"
sanctions_file = "sankt_avam_202101-202601.csv"
efforts_file = "arbm_202101-202601.csv"



# data generating functions
def fetch_or_generate_baseline_variables(month_in_ue_spell:int, eval_window:Tuple=eval_window) -> pl.DataFrame:
    def fetch(month_in_ue_spell=month_in_ue_spell) -> pl.DataFrame:
         if not os.path.exists(os.path.join(output_dir, "baseline_variables.csv")):
             os.makedirs(os.path.join(output_dir), exist_ok=True)
             generate()

         return pl.scan_csv(os.path.join(output_dir, "baseline_variables.csv")).filter(pl.col("month_in_ue_spell") == month_in_ue_spell).drop("month_in_ue_spell").collect()

    def generate(eval_window=eval_window):
        # data
        inflows = InflowsIntoUnemployment(eval_window=eval_window).return_selected_inflows(lazy_mode=False)
        inflows = inflows.select("spell_id_ue", "pid", "inflow_month_ue", "month", "month_in_ue_spell")

        variables = ["persnr", "monat", "geschlecht", "geburtsdatum", "aufenthaltsstatus", "ausbildungsniveau", "muttersprache", "nationalitaet", "zivilstand", "sprachgebiet"] + [f"{lang}_{skill}" for lang in ["de", "fr", "it", "en"] for skill in ["schrift", "muend"]]
        baseline_characteristics = pl.read_csv(os.path.join(input_dir, plasta_master_file), separator="\t", null_values=r"\N").select(variables)
        baseline_characteristics = baseline_characteristics.with_columns(pl.date(pl.col("monat").cast(pl.Utf8).str.slice(0, 4), pl.col("monat").cast(pl.Utf8).str.slice(4, 2), 1).alias("month")).drop("monat")
        baseline_characteristics = baseline_characteristics.rename({"persnr":"pid"})
        baseline_characteristics = baseline_characteristics.with_columns(pl.date(pl.col("geburtsdatum").str.slice(0,4), pl.col("geburtsdatum").str.slice(5,2), pl.col("geburtsdatum").str.slice(8,2)).alias("birthday")).drop("geburtsdatum")
        labels = {v.replace(".csv", ""):pl.read_csv(os.path.join(label_dir, "avam_stammdaten", v), separator=",") for v in os.listdir(os.path.join(label_dir, "avam_stammdaten")) if v.endswith(".csv") and v.replace(".csv", "") in baseline_characteristics.columns}
        baseline_characteristics = baseline_characteristics.with_columns(
            pl.col(v).replace_strict(
                old=df[v],
                new=df["label"],
                default=None,  # codes with no label become null instead of raising
            )
            for v, df in labels.items()
        )
        del labels
        #_counts = baseline_characteristics.group_by(["pid", "month"]).all()
        #_counts = _counts.with_columns(pl.selectors.list().list.unique())
        #_counts = _counts.with_columns(pl.selectors.list().list.len())
        #_counts = _counts.select((pl.selectors.numeric() > 1).sum())
        # only mother tongue is not unique across pid and month
        baseline_characteristics = baseline_characteristics.group_by(["pid", "month"]).agg(pl.col("muttersprache").unique(), pl.selectors.exclude(["pid", "month", "muttersprache"]).first())
        baseline_characteristics = inflows.join(baseline_characteristics, on=["pid", "month"], how="left", validate="1:1")
        del inflows

        # age variables
        # age in years (monthly precision, days of 'birthday' are simulated ) at start of spell
        baseline_characteristics = baseline_characteristics.with_columns(pl.col("birthday").dt.year().cast(pl.Int64).alias("birth_year"))
        baseline_characteristics = baseline_characteristics.with_columns(pl.col("birthday").dt.month().cast(pl.Int64).alias("birth_month"))
        baseline_characteristics = baseline_characteristics.with_columns(pl.col("month").dt.year().cast(pl.Int64).alias("year"))
        baseline_characteristics = baseline_characteristics.with_columns(pl.col("month").dt.month().cast(pl.Int64).alias("month_int"))
        baseline_characteristics = baseline_characteristics.with_columns(((pl.col("year") - pl.col("birth_year")) + (pl.col("month_int") - pl.col("birth_month")) / 12.0).round(2).alias("age"))
        baseline_characteristics = baseline_characteristics.drop(["birthday", "birth_year", "birth_month", "month_int", "year"])

        # age group
        baseline_characteristics = baseline_characteristics.with_columns(
            pl.when(pl.col("age") < 25).then(pl.lit("<25"))
            .when((pl.col("age") >= 25) & (pl.col("age") < 35)).then(pl.lit("25-34"))
            .when((pl.col("age") >= 35) & (pl.col("age") < 45)).then(pl.lit("35-44"))
            .when((pl.col("age") >= 45) & (pl.col("age") < 55)).then(pl.lit("45-54"))
            .when((pl.col("age") >= 55) & (pl.col("age") < 60)).then(pl.lit("55-59"))
            .otherwise(pl.lit(">=60"))
            .alias("age_group")
        )

        # education level
        cov_values_dict = {
            "Keine Angaben":"Missing",
            "keine Angabe":"Missing",
            "weiss nicht":"Missing",
            "Primarstufe - obligatorische Schule":"Compulsory education or less",
            "Sek. I - obligatorische Schule":"Compulsory education or less",
            "Sek. I / II - Übergangsausbildungen (Brückenangebot) od. äq.":"Compulsory education or less",
            "Sek. II - Berufliche Grundbildung EBA od. äq.":"Secondary level: Vocational education and training",
            "Sek. II - Berufliche Grundbildung EFZ od. äq.":"Secondary level: Vocational education and training",
            "Sek. II - Berufsmaturität od. äq.":"Secondary level: Schools",
            "Sek. II - Fachmaturität od. äq.":"Secondary level: Schools",
            "Sek. II - Fachmittelschule oder äq.":"Secondary level: Schools",
            "Sek. II - Gymnasiale Maturität od. äq.":"Secondary level: Schools",
            # "Tertiär - Höhere Berufsbildung, eidg. Fachausweis od. äq.":"Tertiary level: Professional education",
            # "Tertiär - Höhere Berufsbildung, Dipl. od. äq.":"Tertiary level: Professional education",
            # "Tertiär - Bachelor Fachhochschule od. äq.":"Tertiary level: Bachelor",  (no support across treatment versions)
            # "Tertiär - Bachelor universitäre Hochschule od. äq.":"Tertiary level: Bachelor", (no support across treatment versions)
            # "Tertiär - Master Fachhochschule od. äq.":"Tertiary level: Master or PhD",
            # "Tertiär - Master universitäre Hochschule od. äq.":"Tertiary level: Master or PhD",
            # "Tertiär - Doktorat universitäre Hochschule od. äq.":"Tertiary level: Master or PhD",
            "Tertiär - Höhere Berufsbildung, Dipl. od. äq.": "Tertiary level: University/Professional",
            "Tertiär - Höhere Berufsbildung, eidg. Fachausweis od. äq.": "Tertiary level: University/Professional",
            "Tertiär - Bachelor Fachhochschule od. äq.":"Tertiary level: University/Professional",
            "Tertiär - Bachelor universitäre Hochschule od. äq.":"Tertiary level: University/Professional",
            "Tertiär - Master Fachhochschule od. äq.":"Tertiary level: University/Professional",
            "Tertiär - Master universitäre Hochschule od. äq.":"Tertiary level: University/Professional",
            "Tertiär - Doktorat universitäre Hochschule od. äq.":"Tertiary level: University/Professional",
                            }
        baseline_characteristics = baseline_characteristics.with_columns(pl.col("ausbildungsniveau").cast(pl.Utf8).replace(cov_values_dict).cast(pl.Categorical()).alias("education_degree"))
        baseline_characteristics = baseline_characteristics.drop("ausbildungsniveau")

        # females
        baseline_characteristics = baseline_characteristics.with_columns(pl.when(pl.col("geschlecht") == "F").then(True).otherwise(False).alias("female")).drop("geschlecht")

        # language skills
        # proficiency of official languages + english
        cov_values_dict = {"Keine Angaben":None,
                           "sehr gut":3,
                           "gut":2,
                           "Grundkenntnisse":1,
                           "keine Kenntnisse":0
                           }
        for lang_de, lang_en in zip(["de", "fr", "it", "en"], ["german", "french", "italian", "english"]):
            for type_de, type_en in zip(["muend", "schrift"], ["oral", "written"]):
                baseline_characteristics = baseline_characteristics.with_columns(pl.col(f"{lang_de}_{type_de}").cast(pl.Utf8).replace(cov_values_dict).cast(pl.Int64).alias(f"{lang_en}_{type_en}"))
                baseline_characteristics = baseline_characteristics.drop(f"{lang_de}_{type_de}")
        del type_de, type_en, lang_de, lang_en, cov_values_dict

        baseline_characteristics = baseline_characteristics.with_columns([(pl.col(f"{lang}_oral") + pl.col(f"{lang}_written")).alias(f"{lang}_level") for lang in ["german", "french", "italian", "english"]]).drop(pl.selectors.ends_with("oral")).drop(pl.selectors.ends_with("written"))

        m = pl.col("muttersprache")

        def any_in(langs):
            # True if at least one listed mother tongue is in langs
            return m.list.eval(pl.element().is_in(langs)).list.any().fill_null(False)

        official = ["CH-Deutsch", "Deutsch", "Französisch", "Italienisch", "Rätoromanisch"]

        # mother tongue != German/French/Italian/Romansh (none of the listed ones is official)
        baseline_characteristics = baseline_characteristics.with_columns(
            (~any_in(official)).alias("mother_tongue_not_official_language")
        )

        # mother tongue != local language (none of the listed ones is the local language)
        speaks_local = (
            pl.when(pl.col("sprachgebiet") == "Deutsches Sprachgebiet").then(any_in(["CH-Deutsch", "Deutsch"]))
            .when(pl.col("sprachgebiet") == "Französisches Sprachgebiet").then(any_in(["Französisch"]))
            .when(pl.col("sprachgebiet") == "Italienisches Sprachgebiet").then(any_in(["Italienisch"]))
            .when(pl.col("sprachgebiet") == "Rätoromanisches Sprachgebiet").then(any_in(["Rätoromanisch"]))
            .otherwise(False)
        )

        baseline_characteristics = baseline_characteristics.with_columns(
            (~speaks_local).alias("mother_tongue_not_local_language")
        )

        baseline_characteristics = baseline_characteristics.drop(["muttersprache", "sprachgebiet"])

        # marital status
        baseline_characteristics = baseline_characteristics.with_columns(
            pl.when(pl.col("zivilstand") == "Keine Angaben").then(pl.lit("Missing"))
            .when(pl.col("zivilstand") == "ledig").then(pl.lit("Single"))
            .when(pl.col("zivilstand") == "geschieden/EP aufgelöst").then(pl.lit("Divorced/registered partnership dissolved"))
            .otherwise(pl.lit("Married/registered partnership"))
            .alias("marital_status"))
        baseline_characteristics = baseline_characteristics.drop("zivilstand")

        # nationality
        baseline_characteristics = baseline_characteristics.with_columns(pl.when(pl.col("nationalitaet").is_in(["Staat unbekannt", "Staatenlos", "Ohne Nationalität", "Europa, Staat unbekannt", "Afrika, Staat unbekannt"])).then(pl.lit("Remainder"))
                                                                         .when(pl.col("nationalitaet") == "Schweiz").then(pl.lit("Swiss"))
                                                                         .when(pl.col("nationalitaet").is_in(["Deutschland", "Frankreich", "Italien", "Österreich"])).then(pl.lit("Neighboring Country"))
                                                                         .when(pl.col("nationalitaet").is_in(["Belgien",
                                                                                                              "Bulgarien",
                                                                                                              "Dänemark",
                                                                                                              "Finnland",
                                                                                                              "Griechenland",
                                                                                                              "Irland",
                                                                                                              "Luxemburg",
                                                                                                              "Malta",
                                                                                                              "Niederlande",
                                                                                                              "Polen",
                                                                                                              "Portugal",
                                                                                                              "Rumänien",
                                                                                                              "Schweden",
                                                                                                              "Spanien",
                                                                                                              "Ungarn",
                                                                                                              "Zypern",
                                                                                                              "Slowakei",
                                                                                                              "Tschechische Republik",
                                                                                                              "Kroatien",
                                                                                                              "Slowenien",
                                                                                                              "Estland",
                                                                                                              "Lettland",
                                                                                                              "Litauen"])).then(pl.lit("Rest of EU"))
                                                                         .when(pl.col("nationalitaet").is_in(["Albanien",
                                                                                                              "Andorra",
                                                                                                              "Belarus",
                                                                                                              "Bosnien und Herzegowina",
                                                                                                              "Gibraltar",
                                                                                                              "Jugoslawien",
                                                                                                              "Kosovo",
                                                                                                              "Mazedonien",
                                                                                                              "Moldova",
                                                                                                              "Monaco",
                                                                                                              "Montenegro",
                                                                                                              "Norwegen",
                                                                                                              "San Marino",
                                                                                                              "Serbien",
                                                                                                              "Serbien und Montenegro",
                                                                                                              "Tschechoslowakei",
                                                                                                              "Uebriges Europa",
                                                                                                              "Ukraine",
                                                                                                              "Vatikanstadt (Heiliger Stuhl * )",
                                                                                                              "Vereinigtes Königreich"])).then(pl.lit("Remainder"))
                                                                         .otherwise(pl.lit("Remainder")).alias("nationality")
                                                                         ).drop("nationalitaet")

        # residency status/permit
        baseline_characteristics = baseline_characteristics.with_columns(pl.col("aufenthaltsstatus").cast(pl.Utf8).replace({"Keine Angaben":"Missing",
                                                               "Schweiz":"Swiss Citizen",
                                                               "B EU/EFTA (Aufenthaltsbewilligung)":"Resident foreign nationals",
                                                               "B (Aufenthaltsbewilligung)":"Resident foreign nationals",
                                                               "B (Aufenthaltsbewilligung, anerkannte Flüchtlinge)":"Resident foreign nationals",
                                                               "C EU/EFTA (Niederlassungsbewilligung)":"Settled foreign nationals",
                                                               "C (Niederlassungsbewilligung)":"Settled foreign nationals",
                                                               "Ci EU/EFTA (Aufenthaltsbewill. mit Erwerbstätig.)":"Residence permit with gainful employment",
                                                               "Ci (Aufenthaltsbewilligung mit Erwerbstätigkeit)":"Residence permit with gainful employment",
                                                               "F (Vorläufig aufgenommene Ausländer)":"Provisionally admitted foreigners",
                                                               "F (Vorläufig aufgenommene Flüchtlinge)":"Provisionally admitted foreigners",
                                                               "G EU/EFTA (Grenzgängerbewilligung)":"Cross-border commuter permit",
                                                               "G (Grenzgängerbewilligung)":"Cross-border commuter permit",
                                                               "N (Ausweis für Asylsuchende)":"Permit for asylum-seekers/people in need of protection",
                                                               "S (Schutzbedürftige)":"Permit for asylum-seekers/people in need of protection",
                                                               "L EU/EFTA (Kurzaufenthaltsbewilligung)":"Short-term residence permit",
                                                               "L (Kurzaufenthaltsbewilligung)":"Short-term residence permit",
                                                               "EU/EFTA (Stellensuchende Art. 65 Abs. 2 GVO)":"Other",
                                                               "K (Noch nicht abgeklärt)":"Other"
                                                               }).alias("residency_status_granular")).drop("aufenthaltsstatus")
        baseline_characteristics = baseline_characteristics.with_columns(pl.when(pl.col("nationality") == "Swiss").then(pl.lit("Swiss Citizen")).otherwise(pl.col("residency_status_granular")).alias("residency_status_granular"))

        baseline_characteristics = baseline_characteristics.with_columns(pl.when(pl.col("residency_status_granular").is_in(["Swiss Citizen", "Settled foreign nationals"])).then(pl.lit("Permanent Residency or Swiss Citizenship"))
                                                                         .when(pl.col("residency_status_granular").is_in(["Resident foreign nationals", "Residence permit with gainful employment"])).then(pl.lit("Temporary Residence"))
                                                                         .when(pl.col("residency_status_granular")=="Missing").then(pl.lit("Missing"))
                                                                         .otherwise(pl.lit("Other")).alias("residency_status"))
        baseline_characteristics = baseline_characteristics.drop("residency_status_granular")

        baseline_characteristics = baseline_characteristics.drop("pid", "inflow_month_ue")
        baseline_characteristics = baseline_characteristics.sort("spell_id_ue", "month_in_ue_spell")
        baseline_characteristics = baseline_characteristics.drop("month")

        os.makedirs(os.path.join(output_dir), exist_ok=True)
        baseline_characteristics.write_csv(os.path.join(output_dir, "baseline_variables.csv"))

    return fetch()

def fetch_or_generate_benefit_variables(month_in_ue_spell:int, eval_window:Tuple=eval_window) -> pl.DataFrame:
    def fetch(month_in_ue_spell=month_in_ue_spell) -> pl.DataFrame:
        if not os.path.exists(os.path.join(output_dir, "benefit_variables.csv")):
            os.makedirs(os.path.join(output_dir), exist_ok=True)
            generate()

        return pl.scan_csv(os.path.join(output_dir, "benefit_variables.csv")).filter(pl.col("month_in_ue_spell") == month_in_ue_spell).drop("month_in_ue_spell").collect()

    def generate(eval_window=eval_window):
        # data
        inflows = InflowsIntoUnemployment(eval_window=eval_window).return_selected_inflows(lazy_mode=False, collapse=False)
        inflows = inflows.select("spell_id_ue", "pid", "month_in_ue_spell", "month")
        benefit_information = pl.scan_csv(os.path.join(input_dir, asal_master_file), separator="\t", null_values=r"\N", schema_overrides={"grund_pauschale":pl.Utf8}).rename({"persnr":"pid", "monat":"month"}).drop("stes_id")
        benefit_information = benefit_information.select(
            [
                "pid",
                "month",
                # "dat_rf_begin",
                "bezogene_taggelder",
                # "einstelltage",
                "wartetage",
                "krank_taggelder",
                "btr_kinderzulagen",
                "btr_ausbildungszulagen",
                "betroffene_personen",
                "btr_taggeld",
                "iv_code"
            ]
        )
        benefit_information = benefit_information.rename({"betroffene_personen":"num_affected_persons"})
        benefit_information = benefit_information.group_by("pid", "month").sum() # multiple reference periods (Rahmenfristen) within same month
        benefit_information = benefit_information.sort("pid", "month")
        benefit_information = benefit_information.with_columns(pl.date(year=pl.col("month").cast(pl.Utf8).str.slice(0,4).cast(pl.Int64), month=pl.col("month").cast(pl.Utf8).str.slice(4,2).cast(pl.Int64), day=1).alias("month"))
        benefit_information = benefit_information.collect()
        benefit_information = inflows.join(benefit_information, on=["pid", "month"], how="left", validate="1:1")
        benefit_information = benefit_information.sort("spell_id_ue", "month")
        benefit_information = benefit_information.drop("pid")
        benefit_information = inflation_adjustment(benefit_information, "btr_taggeld")
        var_dict = {"bezogene_taggelder":"cum_allowance_days", "wartetage":"cum_waiting_days", "krank_taggelder":"cum_sick_days", "btr_kinderzulagen":"child_allowances", "btr_ausbildungszulagen":"child_training_allowances", "btr_taggeld":"cum_uib_gross"}
        benefit_information = benefit_information.with_columns(pl.col(v).cum_sum().over("spell_id_ue").alias(vl) for v, vl in var_dict.items())
        benefit_information = benefit_information.drop(var_dict.keys())
        benefit_information = benefit_information.with_columns(pl.when((pl.col("child_allowances")>0) | (pl.col("child_training_allowances")>0)).then(True).otherwise(False).alias("receives_child_allowances"))
        benefit_information = benefit_information.drop("child_allowances", "child_training_allowances")
        benefit_information = benefit_information.with_columns(pl.when(pl.col("iv_code")>1).then(True).when(pl.col("iv_code")==0).then(False).otherwise(None).alias("di_claim_or_receipt")).drop("iv_code")
        benefit_information = benefit_information.with_columns(pl.selectors.ends_with("_days").fill_null(0.))
        benefit_information = benefit_information.with_columns(pl.selectors.ends_with("uib_gross").fill_null(0.))
        benefit_information = benefit_information.with_columns(pl.col("num_affected_persons").backward_fill().forward_fill().over("spell_id_ue"))

        os.makedirs(os.path.join(output_dir), exist_ok=True)
        benefit_information = benefit_information.drop("month")
        benefit_information.write_csv(os.path.join(output_dir, "benefit_variables.csv"))

    return fetch()

def fetch_or_generate_consultation_variables(month_in_ue_spell:int, eval_window:Tuple=eval_window) -> pl.DataFrame:
    def fetch(month_in_ue_spell=month_in_ue_spell) -> pl.DataFrame:
        if not os.path.exists(os.path.join(output_dir, "consultation_variables.csv")):
            os.makedirs(output_dir, exist_ok=True)
            generate()

        return pl.scan_csv(os.path.join(output_dir,"consultation_variables.csv")).filter(pl.col("month_in_ue_spell") == month_in_ue_spell).drop("month_in_ue_spell").collect()

    def generate(eval_window=eval_window):
        # data
        inflows = InflowsIntoUnemployment(eval_window=eval_window).return_selected_inflows(lazy_mode=False, collapse=False)
        inflows = inflows.select("spell_id_ue", "pid", "month", "month_in_ue_spell")

        fmt = "%Y-%m-%d %H:%M:%S"
        consultation_data = (
            pl.scan_csv(os.path.join(input_dir, consultation_file), separator="\t")
            .rename({"persnr":"pid"})
            .filter(pl.col("art")==1)
            .drop("stes_id", "art")
            .with_columns(pl.date(year=pl.col("monat").cast(pl.Utf8).str.slice(0,4).cast(pl.Int64), month=pl.col("monat").cast(pl.Utf8).str.slice(4,2).cast(pl.Int64), day=1).alias("month"))
            .with_columns(
            pl.col("dauer_beratung_von").str.to_datetime(fmt).alias("start"),
                pl.col("dauer_beratung_bis").str.to_datetime(fmt).alias("end"),
            ).with_columns((pl.col("end") - pl.col("start")).dt.total_minutes().alias("duration_in_minutes"))
            .select("pid", "month", "duration_in_minutes")
            .collect()
            .group_by(["pid", "month"]).agg(pl.col("duration_in_minutes").sum(), pl.col("duration_in_minutes").count().alias("num_appointments"))
                             )
        consultation_data = inflows.join(consultation_data, on=["pid", "month"], how="left", validate="1:1")
        consultation_data = consultation_data.fill_null(0.)
        consultation_data = consultation_data.sort("spell_id_ue", "month")
        consultation_data = consultation_data.with_columns(pl.col("duration_in_minutes").cum_sum().over("spell_id_ue").alias("cum_sum_min_in_consultation"))
        consultation_data = consultation_data.with_columns(pl.col("num_appointments").cum_sum().over("spell_id_ue").alias("num_consultation_appointments"))
        consultation_data = consultation_data.drop("pid", "month", "duration_in_minutes", "num_appointments")
        consultation_data = consultation_data.with_columns(pl.col(c).cast(pl.Int64).alias(c) for c in ["spell_id_ue", "month_in_ue_spell"])

        os.makedirs(output_dir, exist_ok=True)
        consultation_data.write_csv(os.path.join(output_dir, "consultation_variables.csv"))

    return fetch()

def fetch_or_generate_prospective_occ_variables(month_in_ue_spell:int, eval_window:Tuple=eval_window) -> pl.DataFrame:
    def fetch(month_in_ue_spell=month_in_ue_spell) -> pl.DataFrame:
        if not os.path.exists(os.path.join(output_dir, "prospective_occupational_variables.csv")):
            os.makedirs(output_dir, exist_ok=True)
            generate()

        return pl.scan_csv(os.path.join(output_dir, "prospective_occupational_variables.csv")).filter(pl.col("month_in_ue_spell") == month_in_ue_spell).drop("month_in_ue_spell").collect()

    OCC_VARS = [
        "des_occ_experienced", "des_occ_skilled",
        "seeks_support_role", "seeks_specialist_role", "seeks_management_role",
        "des_occ_search_breadth",
        *[f"seeks_different_job_isco{i}d" for i in range(1, 6)],
        "seeks_higher_isco_skill_level_occ",
        "seeks_higher_digi_comp_occ", "avg_digi_comp_distance_last_des_occ",
        "seeks_lower_routine_task_intensity_occ", "avg_routine_task_distance_last_des_occ",
    ]
    ISCO1D_TO_SKILL_LEVEL = {0: 1, 1: 3, 2: 4, 3: 3, 4: 2, 5: 2, 6: 2, 7: 2, 8: 2, 9: 1}
    KEY = ["pid", "month"]

    # Fallback, if no label file exists. PLEASE CHECK against the AVAM codebook!
    VERMITTELBARKEIT_CODES = {1: "leicht", 2: "mittel", 3: "schwer"}

    def _vermittelbarkeit_code_map(label_dir):
        """Code (as text) -> label. Uses label_dir/stes_berufsdaten/vermittelbarkeit.csv
        (columns: vermittelbarkeit, label), if it exists, otherwise VERMITTELBARKEIT_CODES."""
        path = os.path.join(label_dir, "stes_berufsdaten", "vermittelbarkeit.csv")
        if os.path.exists(path):
            lab = pl.read_csv(path, schema_overrides={"vermittelbarkeit": pl.String})
            return dict(zip(lab["vermittelbarkeit"].str.strip_chars(), lab["label"]))
        return {str(k): v for k, v in VERMITTELBARKEIT_CODES.items()}

    def _month():
        """monat (YYYYMM) -> Date on the 1st of the month."""
        m = pl.col("monat").cast(pl.Int64)
        return pl.date(m // 100, m % 100, 1).alias("month")

    def _flag(col, true_if):
        """True if `true_if`, null if col is null/'Keine Angaben', else False."""
        c = pl.col(col)
        return (pl.when(true_if).then(True)
                .when(c.is_null() | (c == "Keine Angaben")).then(None)
                .otherwise(False))

    def _isco_lookup(lf, folder, indicator, targets, overrides_by_level):
        """Hierarchical ISCO lookup (4d -> 3d -> 2d -> 1d).

        Per row, all `targets` come from the most detailed level at which
        `indicator` is non-null; if none has it, from the 1d level
        (same logic as the original complete/incomplete loop).
        """
        base = os.path.join(os.getcwd(), "data", "raw", folder)
        cols = list(dict.fromkeys([indicator, *targets]))
        for lvl in (4, 3, 2, 1):
            key = f"isco{lvl}d"
            tab = pl.read_csv(os.path.join(base, f"{key}.csv"), schema_overrides=overrides_by_level[lvl])
            tab = tab.unique(key)
            tab.columns = [c.replace("_last_occ", "") for c in tab.columns]
            tab = tab.select(key, *[pl.col(c).alias(f"{c}__{lvl}") for c in cols])
            lf = lf.join(tab.lazy(), on=key, how="left", maintain_order="left")

        def pick(c):
            expr = pl.col(f"{c}__1")
            for lvl in (2, 3, 4):
                expr = pl.when(pl.col(f"{indicator}__{lvl}").is_not_null()).then(pl.col(f"{c}__{lvl}")).otherwise(expr)
            return expr

        return (lf.with_columns(pick(c).alias(c) for c in targets)
                .drop(f"{c}__{lvl}" for c in cols for lvl in (4, 3, 2, 1)))

    def generate(eval_window=eval_window, label_dir=label_dir):
        inflows = (
            InflowsIntoUnemployment(eval_window=eval_window)
            .return_selected_inflows()
            .select(["spell_id_ue", "pid", "month", "month_in_ue_spell"])
            .lazy()
        )

        # desired employment degree (max per person-month)
        asal = (
            pl.scan_csv(os.path.join(input_dir, asal_master_file), separator="\t")
            .select(pl.col("persnr").alias("pid"), _month(),
                    pl.col("vermittlungsgrad").alias("desired_employment_degree"))
            .group_by(KEY).agg(pl.col("desired_employment_degree").max())
        )

        # employability rating
        # The column is read as text so that both numeric codes and text labels work:
        # codes are translated via VERMITTELBARKEIT_CODES (or a label file, if present),
        # text labels ("schwer", "mittel", ...) stay unchanged.
        code_map = _vermittelbarkeit_code_map(label_dir)
        plasta = (
            pl.scan_csv(os.path.join(input_dir, plasta_master_file), separator="\t", schema_overrides={"vermittelbarkeit": pl.String})
            .select(pl.col("persnr").alias("pid"), _month(), pl.col("vermittelbarkeit").str.strip_chars().replace(code_map).alias("employability_rating"))
            .with_columns(
                pl.when(pl.col("employability_rating").is_null()).then(None)
                .when(pl.col("employability_rating") == "Keine Angaben").then(None)
                .when(pl.col("employability_rating") == "schwer").then(pl.lit(0))
                .when(pl.col("employability_rating") == "mittel").then(pl.lit(1))
                .when(pl.col("employability_rating") == "leicht").then(pl.lit(2))
                .alias("employability_rating")
            )
        )
        plasta = (
            pl.scan_csv(os.path.join(input_dir, plasta_master_file), separator="\t")
            .select(pl.col("persnr").alias("pid"), _month(), pl.col("vermittelbarkeit"))
            .with_columns(
                pl.when(pl.col("vermittelbarkeit").is_null()).then(None)
                .when(pl.col("vermittelbarkeit") == -1).then(None)
                .when(pl.col("vermittelbarkeit") == 3).then(pl.lit(0))
                .when(pl.col("vermittelbarkeit") == 2).then(pl.lit(1))
                .when(pl.col("vermittelbarkeit") == 1).then(pl.lit(2))
                .alias("cw_skill_assessment")
            )
            .drop("vermittelbarkeit")
            .collect()
            .group_by(["pid", "month"]).max()
            .lazy()
        )

        # occupations (desired + last), only the columns that are used later
        labels = {v: pl.read_csv(os.path.join(label_dir, "stes_berufsdaten", f"{v}.csv")) for v in ["erfahrung", "funktion", "qualifikation"]}
        occ = (
            pl.scan_csv(os.path.join(input_dir, ind_occ_file), separator="\t", null_values=r"\N")
            .select(
                pl.col("persnr").alias("pid"), _month(),
                (pl.col("gesucht_beruf") == "Y").fill_null(False).alias("des_occ"),
                (pl.col("zuletzt_beruf") == "Y").fill_null(False).alias("last_occ"),
                pl.col("isco5").alias("isco5d"),
                *[pl.col(v).replace_strict(old=df[v], new=df["label"], default=None) for v, df in labels.items()],
            )
            .with_columns((pl.col("isco5d") // 10 ** i).alias(f"isco{5 - i}d") for i in range(1, 5))
            .filter(pl.col("des_occ") | pl.col("last_occ"))
        )
        occ = _isco_lookup(
            occ, "ams_digicomp", indicator="digi_comp_overall", targets=["digi_comp_overall"],
            overrides_by_level={4: None, 3: {"routine_manual_last_occ": pl.Float64},
                                2: {"routine_manual_last_occ": pl.Float64}, 1: {"routine_manual_last_occ": pl.Float64}},
        )
        occ = _isco_lookup(
            occ, "isco_to_routine_classification", indicator="non_routine_analytic", targets=["routine_task_intensity"],
            overrides_by_level={lvl: {"routine_manual_last_occ": pl.Float64} for lvl in (4, 3, 2, 1)},
        )
        isco = [f"isco{i}d" for i in range(1, 6)]

        last_occ = (
            occ.filter(pl.col("last_occ"))
            .group_by(KEY).agg(pl.col(*isco, "digi_comp_overall", "routine_task_intensity").first())
            .select(*KEY, *[pl.col(c).alias(f"last_occ_{c}") for c in
                            [*isco, "digi_comp_overall", "routine_task_intensity"]])
        )

        des, last = "des_occ_", "last_occ_"
        occ_data = (
            occ.filter(pl.col("des_occ"))
            # the original loop ran range(min_year, max_year) -> the last year is excluded
            .filter(pl.col("month").dt.year() < pl.col("month").dt.year().max())
            .select(*KEY, "erfahrung", "qualifikation", "funktion",
                    *[pl.col(c).alias(des + c) for c in [*isco, "digi_comp_overall", "routine_task_intensity"]])
            .join(last_occ, on=KEY, how="left", validate="m:1", maintain_order="left")
            .group_by(KEY).agg(
                _flag("erfahrung",
                      pl.col("erfahrung").is_in(["weniger als 1 Jahr", "1 - 3 Jahre", "mehr als 3 Jahre"])).max().alias(
                    "des_occ_experienced"),
                _flag("qualifikation", pl.col("qualifikation").is_in(["gelernt", "angelernt"])).max().alias(
                    "des_occ_skilled"),
                _flag("funktion", pl.col("funktion") == "Hilfsfunktion").max().alias("seeks_support_role"),
                _flag("funktion", pl.col("funktion") == "Fachfunktion").max().alias("seeks_specialist_role"),
                _flag("funktion", pl.col("funktion") == "Kaderfunktion").max().alias("seeks_management_role"),
                pl.col(des + "isco5d").n_unique().alias("des_occ_search_breadth"),
                # x != y is null as soon as one side is null -> identical to the when/then chain
                *[(pl.col(f"{des}isco{i}d") != pl.col(f"{last}isco{i}d")).max().alias(f"seeks_different_job_isco{i}d")
                  for i in range(1, 6)],
                (pl.col(last + "isco1d").replace(ISCO1D_TO_SKILL_LEVEL) > pl.col(des + "isco1d").replace(
                    ISCO1D_TO_SKILL_LEVEL)).max().alias("seeks_higher_isco_skill_level_occ"),
                (pl.col(last + "digi_comp_overall") < pl.col(des + "digi_comp_overall")).max().alias(
                    "seeks_higher_digi_comp_occ"),
                (pl.col(des + "digi_comp_overall") - pl.col(last + "digi_comp_overall")).max().alias(
                    "avg_digi_comp_distance_last_des_occ"),
                (pl.col(last + "routine_task_intensity") > pl.col(des + "routine_task_intensity")).max().alias(
                    "seeks_lower_routine_task_intensity_occ"),
                (pl.col(last + "routine_task_intensity") - pl.col(des + "routine_task_intensity")).max().alias(
                    "avg_routine_task_distance_last_des_occ"),
            )
        )

        output_data = (
            inflows
            .join(occ_data, on=KEY, how="left", validate="1:1", maintain_order="left")
            .join(plasta, on=KEY, how="left", validate="1:1", maintain_order="left")
            .join(asal, on=KEY, how="left", validate="1:1", maintain_order="left")
            .with_columns(
                *[pl.col(c).fill_null(strategy="forward").fill_null(strategy="backward").over("spell_id_ue") for c in
                  OCC_VARS],
                pl.col("desired_employment_degree").fill_null(strategy="backward").fill_null(strategy="forward").over(
                    "spell_id_ue").alias("des_emp_degree"),
            )
            .drop("pid", "month", "desired_employment_degree")
            .collect()
        )

        os.makedirs(output_dir, exist_ok=True)
        output_data.write_csv(os.path.join(output_dir, "prospective_occupational_variabless.csv"))

    return fetch()

def fetch_or_generate_labor_market_history_variables(month_in_ue_spell:int, eval_window:Tuple=eval_window) -> pl.DataFrame:

    first_year = int(eval_window[0][:4])
    last_year = int(eval_window[1][:4])
    backward_intervals = [6, 12, 18, 24, 36, 48]

    def fetch(month_in_ue_spell=month_in_ue_spell) -> pl.DataFrame:
        if not os.path.exists(os.path.join(output_dir,"lmh_variables.csv")):
            os.makedirs(output_dir, exist_ok=True)
            generate()
        else:
            return pl.read_csv(os.path.join(output_dir, "lmh_variables.csv")).filter(pl.col("month_in_ue_spell")==month_in_ue_spell).drop("month_in_ue_spell")

    def generate(eval_window=eval_window):
        inflows = InflowsIntoUnemployment(eval_window=eval_window).return_selected_inflows()
        inflows = inflows.select("spell_id_ue", "pid", "month", "month_in_ue_spell")

        asal_master_data = (
            pl.scan_csv(os.path.join(input_dir, asal_master_file), separator="\t")
            .select("persnr", "monat", "dat_rf_begin", "btr_taggeld", "vers_verdienst", "beitragsmonate", "einstelltage", "krank_taggelder")
            .rename({"persnr":"pid", "vers_verdienst":"avg_income_last_job", "beitragsmonate":"contribution_months", "einstelltage":"sanction_days", "krank_taggelder":"sick_days"})
            .with_columns(pl.date(year=pl.col("monat").cast(pl.Utf8).str.slice(0, 4).cast(pl.Int64), month=pl.col("monat").cast(pl.Utf8).str.slice(4, 2).cast(pl.Int64), day=1).alias("month"))
            .drop("monat")
            .collect()
            .sort("pid", "month", "dat_rf_begin")
            .group_by(["pid", "month"]).agg([pl.col(c).sum() for c in ["sanction_days", "sick_days", "btr_taggeld"]]+ [pl.col(c).last() for c in ["contribution_months", "avg_income_last_job"]])
        )
        asal_master_data = inflation_adjustment(asal_master_data, "btr_taggeld").rename({"btr_taggeld":"uib_gross"})
        asal_master_data = asal_master_data.sort("pid", "month")

        lmh_vars = inflows.with_columns(pl.col("month").dt.offset_by(f"-{m}mo").alias(f"month_{m}_before") for m in backward_intervals)

        for m in backward_intervals:
            uib = lmh_vars.select("spell_id_ue", "pid", "month", f"month_{m}_before").rename({"month":"cal_month_in_ue"})
            uib = uib.join(asal_master_data.select("pid", "month", "uib_gross"), on="pid", how="left")
            uib = uib.filter((pl.col("month")>=pl.col(f"month_{m}_before")) & (pl.col("month")<pl.col(f"cal_month_in_ue")))
            uib = uib.unique()
            uib = uib.group_by("spell_id_ue", "cal_month_in_ue").agg(pl.col("uib_gross").sum().alias(f"uib_{m}mo_before"))
            uib = uib.rename({"cal_month_in_ue":"month"})
            lmh_vars = lmh_vars.join(uib, on=["spell_id_ue", "month"], how="left")
        del uib

        lmh_vars = lmh_vars.with_columns(((pl.selectors.starts_with("uib")) & (pl.selectors.ends_with("_before"))).fill_null(0.).round(2))
        asal_master_data = asal_master_data.drop("uib_gross")
        lmh_vars = lmh_vars.join(asal_master_data.drop("sanction_days", "sick_days"), on=["pid", "month"], how="left")
        lmh_vars = lmh_vars.with_columns(pl.col(c).forward_fill().backward_fill().over("spell_id_ue").alias(c) for c in ["contribution_months", "avg_income_last_job"])
        del inflows

        ue_info = InflowsIntoUnemployment().return_full_inflows().select("spell_id_ue", "spell_no_ue", "pid", "month", "ue_duration")
        asal_master_data = asal_master_data.drop("contribution_months", "avg_income_last_job")
        ue_info = ue_info.join(asal_master_data, on=["pid", "month"], how="left")
        del asal_master_data
        ue_info = ue_info.with_columns(pl.col(c).fill_null(0) for c in ["sanction_days", "sick_days"])
        ue_info = ue_info.with_columns(pl.when(pl.col("spell_no_ue")==1).then(True).otherwise(False).alias("is_first_spell"))

        _ue_info = ue_info.group_by("spell_id_ue", "pid", "spell_no_ue").agg(pl.col("is_first_spell").max(), pl.col("ue_duration").first(), pl.col("sanction_days").sum(), pl.col("sick_days").sum())
        _ue_info = _ue_info.with_columns((pl.col(c)/pl.col("ue_duration")).alias(f"avg_mo_{c}_prev_spell") for c in ["sick_days", "sanction_days"])
        _ue_info = _ue_info.group_by("spell_id_ue", "pid", "spell_no_ue").max()
        _ue_info = _ue_info.drop("ue_duration", "sanction_days", "sick_days")
        _ue_info = _ue_info.sort("pid", "spell_no_ue")
        _ue_info = _ue_info.with_columns(pl.col(c).shift(1).over("pid").fill_null(0.).alias(c) for c in ["avg_mo_sick_days_prev_spell", "avg_mo_sanction_days_prev_spell"])

        plasta_master_data = (
            pl.scan_csv(os.path.join(input_dir, plasta_master_file), separator="\t")
            .select("persnr", "monat", "alo_dauer")
            .with_columns(pl.date(year=pl.col("monat").cast(pl.Utf8).str.slice(0, 4).cast(pl.Int64), month=pl.col("monat").cast(pl.Utf8).str.slice(4, 2).cast(pl.Int64), day=1).alias("month"))
            .rename({"persnr":"pid", "alo_dauer":"ue_duration_in_days"})
            .drop("monat")
            .sort("pid", "month")
            .collect()
        )
        ue_info = ue_info.join(plasta_master_data, on=["pid", "month"], how="left")
        del plasta_master_data
        _ue_info = _ue_info.join(ue_info.group_by("spell_id_ue").agg(pl.col("ue_duration_in_days").max()), on="spell_id_ue", how="left")
        _ue_info = _ue_info.sort("pid", "spell_no_ue")
        _ue_info = _ue_info.with_columns(pl.col("ue_duration_in_days").cum_sum().over("pid").alias("cum_ue_dur"))
        _ue_info = _ue_info.with_columns((pl.col("cum_ue_dur")/pl.col("spell_no_ue")).alias("avg_dur_in_days"))
        _ue_info = _ue_info.with_columns(pl.col("avg_dur_in_days").shift(1).over("pid").alias("avg_ue_dur_in_days_prev_spells"))
        _ue_info = _ue_info.drop("ue_duration_in_days", "cum_ue_dur", "avg_dur_in_days")
        _ue_info = _ue_info.with_columns(pl.col("avg_ue_dur_in_days_prev_spells").fill_null(0.).round(2))
        _ue_info = _ue_info.drop("pid", "spell_no_ue")
        lmh_vars = lmh_vars.join(_ue_info, on="spell_id_ue", how="left")
        del _ue_info

        ue_info = ue_info.select("spell_id_ue", "pid", "month")
        for m in backward_intervals:
            share_ue = lmh_vars.select("spell_id_ue", "pid", "month", f"month_{m}_before").rename({"month": "cal_month_in_ue"})
            share_ue = share_ue.join(ue_info, on="pid", how="left")
            share_ue = share_ue.filter(((pl.col("month")>=pl.col(f"month_{m}_before")) & (pl.col("month")<pl.col("cal_month_in_ue"))))
            share_ue = share_ue.unique()
            share_ue = share_ue.sort("spell_id_ue", "cal_month_in_ue", f"month_{m}_before", "month")
            share_ue = share_ue.group_by("spell_id_ue", "cal_month_in_ue").len().rename({"len":"count"})
            share_ue = share_ue.with_columns((pl.col("count")/m).alias(f"share_ue_{m}mo_before").round(2))
            share_ue = share_ue.rename({"cal_month_in_ue":"month"})
            share_ue = share_ue.select("spell_id_ue", "month", f"share_ue_{m}mo_before")
            lmh_vars = lmh_vars.join(share_ue, on=["spell_id_ue", "month"], how="left")
            lmh_vars = lmh_vars.with_columns(pl.col(f"share_ue_{m}mo_before").fill_null(0.).round(2))
            lmh_vars = lmh_vars.drop(f"month_{m}_before")
        del ue_info, share_ue

        lmh_vars = lmh_vars.drop("pid", "month")

        os.makedirs(output_dir, exist_ok=True)
        lmh_vars.write_csv(os.path.join(output_dir, f"lmh_variables.csv"))

    return fetch()

def fetch_or_generate_labor_market_macro_variables(month_in_ue_spell:int, eval_window:Tuple=eval_window) -> pl.DataFrame:
    MONTHS_DE = {
        "Januar": 1, "Februar": 2, "März": 3, "April": 4, "Mai": 5, "Juni": 6,
        "Juli": 7, "August": 8, "September": 9, "Oktober": 10, "November": 11, "Dezember": 12,
    }
    MEASURES = {
        "Arbeitslosenquote": "ue_rate",
        "Registrierte Arbeitslose": "registered_ue",
        "Registrierte Stellensuchende": "registered_jobseekers",
    }

    CANTON_TO_MAJOR_REGION = {
        # 'Keine Angaben': "Missing",
        'A': 'Abroad',
        'ZH': 'Zürich',
        'GE': 'Région lémanique',
        'VD': 'Région lémanique',
        'VS': 'Région lémanique',
        'BE': 'Espace Mittelland',
        'FR': 'Espace Mittelland',
        'NE': 'Espace Mittelland',
        'JU': 'Espace Mittelland',
        'SO': 'Espace Mittelland',
        'BS': 'Nordwestschweiz',
        'BL': 'Nordwestschweiz',
        'AG': 'Nordwestschweiz',
        'LU': 'Zentralschweiz',
        'ZG': 'Zentralschweiz',
        'SZ': 'Zentralschweiz',
        'UR': 'Zentralschweiz',
        'OW': 'Zentralschweiz',
        'NW': 'Zentralschweiz',
        'SG': 'Ostschweiz',
        'TG': 'Ostschweiz',
        'SH': 'Ostschweiz',
        'AR': 'Ostschweiz',
        'AI': 'Ostschweiz',
        'GL': 'Ostschweiz',
        'GR': 'Ostschweiz',
        'TI': 'Ticino',
    }

    CANTON_NAME_TO_ABBR = {
        'Aargau': 'AG',
        'Appenzell Ausserrhoden': 'AR',
        'Appenzell Innerrhoden': 'AI',
        'Basel-Landschaft': 'BL',
        'Basel-Stadt': 'BS',
        'Bern': 'BE',
        'Freiburg': 'FR',
        'Genf': 'GE',
        'Glarus': 'GL',
        'Graubünden': 'GR',
        'Jura': 'JU',
        'Luzern': 'LU',
        'Neuenburg': 'NE',
        'Nidwalden': 'NW',
        'Obwalden': 'OW',
        'Schaffhausen': 'SH',
        'Schwyz': 'SZ',
        'Solothurn': 'SO',
        'St. Gallen': 'SG',
        'Tessin': 'TI',
        'Thurgau': 'TG',
        'Uri': 'UR',
        'Waadt': 'VD',
        'Wallis': 'VS',
        'Zug': 'ZG',
        'Zürich': 'ZH',
    }

    def fetch(month_in_ue_spell=month_in_ue_spell) -> pl.DataFrame:
        if not os.path.exists(os.path.join(output_dir, "labor_market_macro_variables.csv")):
            os.makedirs(output_dir, exist_ok=True)
            generate()

        return pl.scan_csv(os.path.join(output_dir, "labor_market_macro_variables.csv")).filter(pl.col("month_in_ue_spell") == month_in_ue_spell).drop("month_in_ue_spell").collect()

    def generate(eval_window=eval_window):
        seco_amstat = pl.read_excel(os.path.join(input_dir, "2.1 Arbeitslosenquoten.xlsx"))
        seco_amstat.columns = [f"{seco_amstat[0, _]}_{seco_amstat[1, _]}" for _ in range(len(seco_amstat.columns))]
        seco_amstat = seco_amstat.slice(offset=2)
        seco_amstat = seco_amstat.drop(pl.selectors.contains("Metriken"))
        seco_amstat = seco_amstat.drop(pl.selectors.starts_with("Gesamt"))
        seco_amstat = seco_amstat.rename({"Kanton_None":"canton"})
        seco_amstat = seco_amstat.filter(pl.col("canton")!="Gesamt")
        seco_amstat = (
            seco_amstat.unpivot(index="canton", variable_name="var", value_name="value")
            .with_columns(
                pl.col("var").str.split_exact("_", 1).struct.rename_fields(["period", "measure"])
            )
            .unnest("var")
            .with_columns(
                pl.date(
                    year=pl.col("period").str.split(" ").list.get(1).cast(pl.Int32),
                    month=pl.col("period").str.split(" ").list.get(0).replace_strict(MONTHS_DE, return_dtype=pl.Int8),
                    day=1,
                ).alias("month"),
                pl.col("measure").replace_strict(MEASURES),
                pl.col("value").cast(pl.Float64, strict=False),
            )
            .drop("period")
        )
        seco_amstat = (
            seco_amstat.pivot(on="measure", index=["canton", "month"], values="value")
            .sort("canton", "month")
        )
        seco_amstat = seco_amstat.with_columns((pl.col("registered_ue")*100/pl.col("ue_rate")).round(0).cast(pl.Int64).alias("labor_force")).drop("registered_ue")
        seco_amstat = seco_amstat.with_columns(pl.col("registered_jobseekers").cast(pl.Int64))

        seco_amstat = seco_amstat.with_columns(pl.col("canton").replace(CANTON_NAME_TO_ABBR).alias("canton"))

        def _read_fso_data(file_name:str, variable_name:str):
            if file_name=="CH1.BESTA,DF_BESTA_EMPL2,1.0.0,filtered,2026-12-20 17-27-32.xlsx":
                data = pl.read_excel(os.path.join(input_dir, "..", "fso", file_name))
                fso_q = data.filter(pl.col("__UNNAMED__1").is_not_null())
                fso_q = fso_q.drop("__UNNAMED__1")
                fso_q = fso_q.filter(pl.col(fso_q.columns[0])!="Grossregion")
                fso_q.columns= [str(fso_q[0,c]) for c in fso_q.columns]
                fso_q = fso_q.drop("None")
                fso_q = fso_q.rename({"Zeitperiode":"major_region"})
                fso_q = fso_q.filter(pl.col("major_region")!="Zeitperiode")
                fso_empl_b2f = fso_q.slice(0,7)
                fso_empl_b2f.columns = [f"{c}_b2f" if c!="major_region" else c for c in fso_empl_b2f.columns]
                fso_empl_g2s = fso_q.slice(14,7)
                fso_empl_g2s.columns = [f"{c}_g2s" if c != "major_region" else c for c in fso_empl_g2s.columns]
                data = fso_empl_b2f.join(fso_empl_g2s, on="major_region", how="left")
                del fso_q, fso_empl_b2f, fso_empl_g2s

                data = (
                    data.unpivot(
                        index="major_region",
                        on=pl.selectors.matches(r"^\d{4}-Q\d_(b2f|g2s)$"),
                        variable_name="key",
                        value_name="employment",
                    )
                    .with_columns(
                        pl.col("key").str.split_exact("_", 1)
                        .struct.rename_fields(["quarter", "noga_sector"])
                    )
                    .unnest("key")
                    .with_columns(
                        pl.col("employment").cast(pl.Float64),
                        # first day of the quarter, for sorting and the 1-year lag
                        quarter_date=pl.date(
                            pl.col("quarter").str.slice(0, 4).cast(pl.Int32),
                            (pl.col("quarter").str.slice(-1).cast(pl.Int32) - 1) * 3 + 1,
                            1,
                        ),
                    )
                )

                lag = data.select(
                    "major_region",
                    "noga_sector",
                    pl.col("quarter_date").dt.offset_by("1y"),
                    pl.col("employment").alias("employment_lag4"),
                )

                data = (
                    data.join(lag, on=["major_region", "noga_sector", "quarter_date"], how="left")
                    .with_columns(
                        growth_yoy=(pl.col("employment") - pl.col("employment_lag4"))
                                   / pl.col("employment_lag4")
                    )
                    .sort("major_region", "noga_sector", "quarter_date")
                    .select(
                        "major_region", "quarter", "quarter_date", "noga_sector",
                        "employment", "employment_lag4", "growth_yoy",
                    )
                )
                data = data.rename({"growth_yoy":variable_name})
                data = data.select("major_region", "noga_sector", "quarter", "empl_growth_rate_yoy")
                data = data.filter(pl.col("empl_growth_rate_yoy").is_not_null())
                data = data.with_columns((pl.col("empl_growth_rate_yoy")*100).round(2))
                data = data.with_columns(pl.col("noga_sector").replace_strict({"b2f":"B-F", "g2s":"G-S"}))
            else:
                data = pl.read_excel(os.path.join(input_dir, "..", "fso", file_name))
                data = data.filter(pl.col("__UNNAMED__1").is_not_null())
                data = data.drop("__UNNAMED__1")
                data.columns = [f"{data[0, _]}_{data[1, _]}" for _ in range(len(data.columns))]
                data = data.drop("None_None")
                data = data.rename({"Zeitperiode_Grossregion":"major_region"})
                data = data.filter(~pl.col("major_region").is_in(["Grossregion", "Zeitperiode"]))
                data = data.with_columns(pl.selectors.contains("Q").cast(pl.Float64))
                data = (
                    data.unpivot(index="major_region", variable_name="quarter", value_name=variable_name)
                    .with_columns(
                        pl.col("quarter").str.strip_chars_end("_"),
                        pl.col(variable_name).cast(pl.Float64, strict=False),
                    )
                    .select("major_region", "quarter", variable_name)
                    .sort("major_region", "quarter")
                )

            data = data.with_columns(pl.col("quarter").str.replace("-", ""))

            return data

        fso = _read_fso_data(file_name="CH1.BESTA,DF_BESTA_PREV2,1.0.0,filtered,2026-12-20 13-47-18.xlsx", variable_name="employment_prospects_indicator").join(
            _read_fso_data(file_name="CH1.BESTA,DF_BESTA_VAC2,1.0.0,filtered,2026-12-20 13-44-31.xlsx", variable_name="open_vacancies"),
            on=["major_region", "quarter"],
            how="full",
        )
        fso = fso.with_columns(pl.when(pl.col(c).is_null()).then(pl.col(f"{c}_right")).otherwise(pl.col(c)).alias(c) for c in ["quarter", "major_region"])
        fso = fso.drop(pl.selectors.ends_with("_right"))
        fso = fso.with_columns(pl.col("open_vacancies").cast(pl.Int64))
        fso = fso.with_columns(pl.col("quarter").replace("-", ""))
        fso_empl_growth = _read_fso_data("CH1.BESTA,DF_BESTA_EMPL2,1.0.0,filtered,2026-12-20 17-27-32.xlsx", "empl_growth_rate_yoy""")

        inflows = (
            InflowsIntoUnemployment(eval_window=eval_window)
            .return_selected_inflows(lazy_mode=True, collapse=False)
            .select(["spell_id_ue","pid", "month", "month_in_ue_spell"])
            .collect()
                      )
        plasta_master_data = (
            pl.scan_csv(os.path.join(input_dir, plasta_master_file), separator="\t", schema_overrides={"monat":pl.Utf8})
            .select("persnr", "monat", "berater_id", "rav_id", "kanton")
            .with_columns(pl.date(pl.col("monat").str.slice(0,4).cast(pl.Int64), pl.col("monat").str.slice(4,2).cast(pl.Int64),1).alias("month"))
            .drop("monat")
            .rename({"persnr":"pid", "kanton":"canton", "berater_id":"caseworker_id", "rav_id":"pes_id"})
            .with_columns(pl.col("canton").replace_strict(CANTON_TO_MAJOR_REGION).alias("major_region"))
            .with_columns(
                pl.concat_str(
                    pl.col("month").dt.year(),
                    pl.lit("Q"),
                    pl.col("month").dt.quarter(),
                ).alias("quarter"))
            .collect()
        )
        avg_num_js_per_cw = plasta_master_data.select("pid", "month", "caseworker_id", "pes_id")
        avg_num_js_per_cw = avg_num_js_per_cw.group_by("pes_id", "month").agg(pl.col("pid").n_unique().alias("no_js"), pl.col("caseworker_id").n_unique().alias("no_cw"))
        avg_num_js_per_cw = avg_num_js_per_cw.sort("pes_id", "no_js")
        # ratio: number of job seekers to caseworkers in each PES
        avg_num_js_per_cw = avg_num_js_per_cw.with_columns((pl.col("no_js")/pl.col("no_cw")).round(0).cast(pl.Int64).alias("avg_num_js_per_cw"))
        avg_num_js_per_cw = avg_num_js_per_cw.select("pes_id", "month", "avg_num_js_per_cw")
        labor_market_macro_vars = plasta_master_data.join(avg_num_js_per_cw, on=["pes_id", "month"], how="left")
        del avg_num_js_per_cw
        labor_market_macro_vars = labor_market_macro_vars.drop("caseworker_id", "pes_id")
        del plasta_master_data

        # unemployment rate, jobseeker, labor force (AMSTAT, monthly)
        labor_market_macro_vars = labor_market_macro_vars.join(seco_amstat, on=["canton", "month"], how="left", validate="m:1")
        labor_market_macro_vars = labor_market_macro_vars.drop("canton")
        del seco_amstat

        # employment prospects indicator, number of open vacancies (FSO, quartely)
        labor_market_macro_vars = labor_market_macro_vars.join(fso, on=["major_region", "quarter"], how="left", validate="m:1")
        del fso

        # quarter-to-quarter employment growth rate
        last_noga_js = (
            pl.scan_csv(os.path.join(input_dir, ind_occ_file), separator="\t", schema_overrides={"monat":pl.Utf8})
            .select("persnr", "monat", "noga6_letztag")
            .rename({"persnr":"pid"})
            .unique()
            .with_columns(pl.date(pl.col("monat").str.slice(0, 4).cast(pl.Int64), pl.col("monat").str.slice(4, 2).cast(pl.Int64), 1).alias("month"))
            .drop("monat")
            .collect()
            .group_by("pid", "month").first()
            .with_columns(pl.col("noga6_letztag").cast(pl.Utf8).str.zfill(6).str.slice(0, 2).cast(pl.Int64))
        )

        last_noga_js = last_noga_js.with_columns(
            pl.when(pl.col("noga6_letztag").is_between(1, 3)).then(pl.lit("A"))
            .when(pl.col("noga6_letztag").is_between(5, 43)).then(pl.lit("B-F"))
            .when(pl.col("noga6_letztag").is_between(45, 96)).then(pl.lit("G-S"))
            .otherwise(None)
            .alias("noga_sector")
        )
        last_noga_js = last_noga_js.drop("noga6_letztag")
        labor_market_macro_vars = labor_market_macro_vars.join(last_noga_js, on=["pid", "month"], how="left")
        del last_noga_js
        labor_market_macro_vars = labor_market_macro_vars.sort("pid", "month")
        labor_market_macro_vars = labor_market_macro_vars.join(fso_empl_growth, on=["major_region", "quarter", "noga_sector"], how="left", validate="m:1")
        del fso_empl_growth
        labor_market_macro_vars = labor_market_macro_vars.drop( "noga_sector", "major_region")
        labor_market_macro_vars = labor_market_macro_vars.group_by("pid", "month").first()

        labor_market_macro_vars = inflows.join(labor_market_macro_vars, on=["pid", "month"], how="left", validate="1:1")
        # del inflows

        labor_market_macro_vars = labor_market_macro_vars.drop("quarter", "month", "pid")
        os.makedirs(output_dir, exist_ok=True)
        labor_market_macro_vars.write_csv(os.path.join(output_dir, "labor_market_macro_variables.csv"))

    return fetch()

def fetch_or_generate_regional_variables(month_in_ue_spell:int, eval_window:Tuple=eval_window) -> pl.DataFrame:

    CANTON_TO_MAJOR_REGION = {
        # 'Keine Angaben': "Missing",
        'A': 'Abroad',
        'ZH': 'Zurich',
        'GE': 'Lake Geneva Region',
        'VD': 'Lake Geneva Region',
        'VS': 'Lake Geneva Region',
        'BE': 'Espace Mittelland',
        'FR': 'Espace Mittelland',
        'NE': 'Espace Mittelland',
        'JU': 'Espace Mittelland',
        'SO': 'Espace Mittelland',
        'BS': 'Northwestern Switzerland',
        'BL': 'Northwestern Switzerland',
        'AG': 'Northwestern Switzerland',
        'LU': 'Central Switzerland',
        'ZG': 'Central Switzerland',
        'SZ': 'Central Switzerland',
        'UR': 'Central Switzerland',
        'OW': 'Central Switzerland',
        'NW': 'Central Switzerland',
        'SG': 'Eastern Switzerland',
        'TG': 'Eastern Switzerland',
        'SH': 'Eastern Switzerland',
        'AR': 'Eastern Switzerland',
        'AI': 'Eastern Switzerland',
        'GL': 'Eastern Switzerland',
        'GR': 'Eastern Switzerland',
        'TI': 'Ticino',
    }
    CANTON_TO_ENGLISCH = {
        # 'Keine Angaben': "Missing",
        'A': 'Abroad',
        'ZH': 'Zurich',
        'GE': 'Geneva',
        'VD': 'Vaud',
        'VS': 'Valais',
        'BE': 'Bern',
        'FR': 'Fribourg',
        'NE': 'Neuchâtel',
        'JU': 'Jura',
        'SO': 'Solothurn',
        'BS': 'Basel-Stadt',
        'BL': 'Basel-Landschaft',
        'AG': 'Aargau',
        'LU': 'Lucerne',
        'ZG': 'Zug',
        'SZ': 'Schwyz',
        'UR': 'Uri',
        'OW': 'Obwalden',
        'NW': 'Nidwalden',
        'SG': 'St. Gallen',
        'TG': 'Thurgau',
        'SH': 'Schaffhausen',
        'AR': 'Appenzell Ausserrhoden',
        'AI': 'Appenzell Innerrhoden',
        'GL': 'Glarus',
        'GR': 'Graubünden',
        'TI': 'Ticino',
    }

    def fetch(month_in_ue_spell=month_in_ue_spell) -> pl.DataType:
        if not os.path.exists(os.path.join(output_dir, "regional_variables.csv")):
            os.makedirs(os.path.join(output_dir), exist_ok=True)
            generate()

        return pl.scan_csv(os.path.join(output_dir, "regional_variables.csv")).filter(pl.col("month_in_ue_spell") == month_in_ue_spell).drop("month_in_ue_spell").collect()

    def generate(eval_window=eval_window):
        # data
        inflows = (
            InflowsIntoUnemployment(eval_window=eval_window)
            .return_selected_inflows()
            .select("spell_id_ue", "pid", "month", "month_in_ue_spell")
        )

        regional_variables = (
            pl.read_csv(
                os.path.join(input_dir, plasta_master_file),
                separator="\t",
                null_values=r"\N",
                columns=["persnr", "monat", "gemeindetyp9", "groessenklasse", "kanton"],
            )
            .with_columns(
                pl.date(pl.col("monat") // 100, pl.col("monat") % 100, 1).alias("month")
            )
            .drop("monat")
            .rename({"persnr": "pid"})
            .sort("pid", "month")
            .with_columns(
                pl.col(c).replace_strict(read_labels(c, "avam_stammdaten"), return_dtype=pl.String)
                for c in ["gemeindetyp9", "groessenklasse"]
            )
        )


        # urbanity score of municipality (1: rural, 2: periurban, 3: urban)
        regional_variables = regional_variables.with_columns(
            pl.col("gemeindetyp9").cast(pl.Utf8).replace_strict({"Keine Angaben":None,
                                                                 "Ländliche Zentrumsgemeinde":1,
                                                                 "Ländliche zentral gelegene Gemeinde":1,
                                                                 "Ländliche periphere Gemeinde":1,
                                                                 "Periurbane Gemeinde hoher Dichte":2,
                                                                 "Periurbane Gemeinde mittlerer Dichte":2,
                                                                 "Periurbane Gemeinde geringer Dichte":2,
                                                                 "Städtische Gemeinde einer grossen Agglomeration":3,
                                                                 "Städtische Gemeinde einer mittelgrossen Agglomeration":3,
                                                                 "Städtische Gemeinde einer kleinen oder ausserhalb einer Agglomeration":3
                                                                 }).cast(pl.Int64).alias(
                "municipality_urbanity_score")).drop("gemeindetyp9")

        # population size categories
        regional_variables = regional_variables.with_columns(pl.col("groessenklasse").cast(pl.Utf8).replace({
            "Keine Angaben":"Missing",
            "100'000 Einwohner und mehr":"50,000 or more inhabitants",
            "50'000 - 99'999 Einwohner":"50,000 or more inhabitants",
            "20'000 - 49'999 Einwohner":"10,000 - 49,999 inhabitants",
            "10'000 - 19'999 Einwohner":"10,000 - 49,999 inhabitants",
            "5'000 - 9'999 Einwohner":"less than 10,000 inhabitants",
            "2'000 - 4'999 Einwohner":"less than 10,000 inhabitants",
            "1'000 - 1'999 Einwohner":"less than 10,000 inhabitants",
            "< 1'000 Einwohner":"less than 10,000 inhabitants"
        }).cast(pl.Categorical()).alias("municipality_population_size")).drop("groessenklasse")

        # canton
        regional_variables = regional_variables.with_columns(pl.col("kanton").replace(CANTON_TO_ENGLISCH).alias("canton"))

        # major region
        regional_variables = regional_variables.with_columns(pl.col("kanton").replace(CANTON_TO_MAJOR_REGION).alias("major_region"))
        regional_variables = regional_variables.drop("kanton")

        #
        regional_variables = regional_variables.sort("pid", "month")
        regional_variables = regional_variables.group_by("pid", "month").last()
        regional_variables = inflows.join(regional_variables, on=["pid", "month"], how="left", validate="1:1")
        del inflows

        os.makedirs(output_dir, exist_ok=True)
        regional_variables = regional_variables.drop("pid", "month")
        regional_variables.write_csv(os.path.join(output_dir, "regional_variables.csv"))

    return fetch()

def fetch_or_generate_sanction_variables(month_in_ue_spell:int, eval_window:Tuple=eval_window) -> pl.DataFrame:


    def fetch(month_in_ue_spell=month_in_ue_spell):
        if not os.path.exists(os.path.join(output_dir, "sanction_variables.csv")):
            os.makedirs(output_dir, exist_ok=True)
            generate()

        return pl.scan_csv(os.path.join(output_dir,"sanction_variables.csv")).filter(pl.col("month_in_ue_spell") == month_in_ue_spell).drop("month_in_ue_spell").collect()

    def generate(eval_window=eval_window):
        # data
        inflows = (
            InflowsIntoUnemployment(eval_window=eval_window)
            .return_selected_inflows()
            .select("spell_id_ue", "pid", "month", "month_in_ue_spell")
        )

        sanction_data = (
            pl.scan_csv(
                os.path.join(input_dir, sanctions_file),
                separator="\t",
                null_values=r"\N",
                schema_overrides={"monat": pl.Utf8},
            )
            .select(
                pl.col("persnr").alias("pid"),
                (pl.col("monat").replace({"-2": None}) + "01").str.to_date("%Y%m%d").alias("month"),
                pl.col("anz_einstelltage").alias("no_sanction_days"),
                #pl.col("code_grund_sachverhalt"),
            )
            #.with_columns(pl.col("code_grund_sachverhalt").replace_strict(read_labels("code_grund_sachverhalt", "avam_sanktionen"), return_dtype=pl.String).alias("sanction_reason"))
            #.drop("code_grund_sachverhalt")
            .sort("pid", "month")
            .collect()
        )
        # sanction_data = sanction_data.with_columns(pl.when(pl.col("sanction_reason").is_in(["fehlende Arbeitsbemühungen während Arbeitslosigkeit (lit. c)", "ungenügende Arbeitsbemühungen während Arbeitslosigkeit (lit. c)"])).then(True).otherwise(False).alias("self_inflicted_unemployment")).drop("sanction_reason")
        sanction_data = sanction_data.group_by(["pid", "month"]).agg([pl.col(col).max().alias(col) for col in [
            #"self_inflicted_unemployment",
            "no_sanction_days"
        ]])

        # number of sanction days (measured relative to program start month in spell for treated/current month for future- or never-treated)
        sanction_data = inflows.join(sanction_data, on=["pid", "month"], how="left", validate="1:1")
        # sanction_data = sanction_data.with_columns(pl.col("self_inflicted_unemployment").fill_null(False).over("spell_id_ue"))
        sanction_data = sanction_data.with_columns(pl.col("no_sanction_days").fill_null(0.).cum_sum().over("spell_id_ue").alias("cum_sum_num_sanction_days")).drop("no_sanction_days")

        # sanctioned at least once within spell because of insufficient job search efforts during spell = self-inflicted unemployment (measured relative to program start month in spell for treated/current month for never-treated)
        # sanction_data = sanction_data.with_columns(pl.col("self_inflicted_unemployment").cum_sum().over("spell_id_ue"))
        # sanction_data = sanction_data.with_columns(pl.when(pl.col("self_inflicted_unemployment")>0).then(True).otherwise(False).alias(f"at_least_once_sanctioned_for_insufficient_search_efforts")).drop("self_inflicted_unemployment")

        os.makedirs(output_dir, exist_ok=True)
        sanction_data.write_csv(os.path.join(output_dir, "sanction_variables.csv"))

    return fetch()

def fetch_or_generate_search_effort_variables(month_in_ue_spell:int, eval_window:Tuple=eval_window) -> pl.DataFrame:


    def fetch(month_in_ue_spell=month_in_ue_spell) -> pl.DataFrame:
        if not os.path.exists(os.path.join(output_dir, "search_effort_variables.csv")):
            os.makedirs(output_dir, exist_ok=True)
            generate()

        return pl.scan_csv(os.path.join(output_dir, "search_effort_variables.csv")).filter(pl.col("month_in_ue_spell") == month_in_ue_spell).drop("month_in_ue_spell").collect()

    def generate(eval_window=eval_window):
        # data
        inflows = (
            InflowsIntoUnemployment(eval_window=eval_window)
            .return_selected_inflows()
            .select("spell_id_ue", "pid", "month", "month_in_ue_spell")
        )
        search_efforts_data = (
            pl.scan_csv(os.path.join(input_dir, efforts_file), separator="\t", null_values=r"\N", schema_overrides={"monat": pl.Utf8, "beurteil":pl.Utf8})
            .select(["persnr", "monat", "anz_bewerbungen_ist", "beurteil"])
            .with_columns(pl.date(year=pl.col("monat").cast(pl.Utf8).str.slice(0, 4).cast(pl.Int64), month=pl.col("monat").cast(pl.Utf8).str.slice(4, 2).cast(pl.Int64), day=1).alias("month"))
            .drop("monat")
            .with_columns(pl.col("beurteil").cast(pl.Int64).replace_strict(read_labels("beurteil", "arbeitsbemuehungen"), return_dtype=pl.String))
            .rename({"persnr":"pid", "anz_bewerbungen_ist":"num_applications", "beurteil":"job_search_effort_assessment"})
            .sort("pid", "month")
            .collect()
        )

        search_efforts_data = search_efforts_data.group_by(["pid", "month"]).agg(pl.col("job_search_effort_assessment").unique(), pl.col("num_applications").sum())
        search_efforts_data = search_efforts_data.sort("pid", "month")

        # cumulative sum of number of applications (since 2009 only; measured relative to program start month in spell for treated/current month for future- or never-treated)
        # indicator for at least one insufficient job search effort assessment within spell (measured relative to program start month in spell for treated/current month for never-treated)
        search_efforts_data = inflows.join(search_efforts_data, on=["pid", "month"], how="left", validate="1:1")
        del inflows

        search_efforts_data = search_efforts_data.with_columns(pl.col("num_applications").fill_null(0))
        search_efforts_data = search_efforts_data.with_columns(
            pl.when(pl.col("job_search_effort_assessment").list.contains("ungenügend")).then(pl.lit("Yes"))
            .when(pl.col("job_search_effort_assessment").is_null()).then(pl.lit("Missing"))
            .otherwise(pl.lit("No"))
            .alias("insufficient_efforts")
        )
        search_efforts_data = search_efforts_data.drop("job_search_effort_assessment")
        search_efforts_data = search_efforts_data.with_columns(pl.col("num_applications").cum_sum().over("spell_id_ue").alias("cum_sum_applications"))
        search_efforts_data = search_efforts_data.drop("num_applications")

        os.makedirs(output_dir, exist_ok=True)
        search_efforts_data.write_csv(os.path.join(output_dir, "search_effort_variables.csv"))

    return fetch()

def fetch_or_generate_covs_at_inflow(eval_window:Tuple=eval_window):

    EXPERIENCE_LAST_OCC_VALUE_DICT = {
        None:"Missing",
        "Keine Angaben":"Missing",
        "keine Erfahrung":"< 1 Year",
        "weniger als 1 Jahr":"< 1 Year",
        "1 - 3 Jahre": "1-3 Years",
        "mehr als 3 Jahre": "> 3 Years"
        }
    ROLE_LAST_OCC_VALUES_DICT = {
            "Keine Angaben": "Missing",
            "selbständigerwerbend": "Other",
            "Kaderfunktion": "Executive Position",
            "Fachfunktion": "Specialist Position",
            "Hilfsfunktion": "Support Function",
            "Lehrling": "Other",
            "Heimarbeit": "Other",
            "Schüler": "Other",
            "Student": "Other",
            "Praktikant": "Other",
            None:"Missing"
        }
    QUAL_LAST_OCC_VALUES_DICT = {
        "Keine Angaben": "Missing",
        "gelernt":"Skilled",
        "ungelernt":"Unskilled",
        "angelernt":"Semi-skilled"
    }
    ISCO1D_VALUES_DICT = {
            0: "Armed forces occupations",
            1: "Managers",
            2: "Professionals",
            3: "Technicians and associate professionals",
            4: "Clerical support workers",
            5: "Service and sales workers",
            6: "Skilled agricultural, forestry and fishery workers",
            7: "Craft and related trades workers",
            8: "Plant and machine operators, and assemblers",
            9: "Elementary occupations",
            -1: "Missing",
        }
    NOGA2D_VALUES_DICT = {
        "Unclassified": "Unclassified",
        "High-tech manufacturing": "High-Tech Manufacturing/Knowledge-Intensive Services",
        "Low-tech manufacturing": "Low-Tech Manufacturing/Less Knowledge-Intensive Services",
        "Knowledge Intensive Services": "High-Tech Manufacturing/Knowledge-Intensive Services",
        "Less Knowledge Intensive Services": "Low-Tech Manufacturing/Less Knowledge-Intensive Services",
    }

    def fetch():
        if os.path.exists(os.path.join(output_dir, "covs_at_inflow.csv")):
            return pl.read_csv(os.path.join(output_dir, "covs_at_inflow.csv"))
        else:
            generate()

    def generate(eval_window=eval_window):
        # covariates measured relative to month of inflow into unemployment
        print(f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} - Generating covariates measured relative to month of inflow into unemployment")
        covs_at_inflow = (
            InflowsIntoUnemployment(eval_window=eval_window)
                          .return_selected_inflows()
                          .filter(pl.col("month_in_ue_spell") == 1)
                          .select(["spell_id_ue", "inflow_month_ue", "pid"])
                          .sort("spell_id_ue")
                          )

        # quarter of inflow
        covs_at_inflow = covs_at_inflow.with_columns((pl.col("inflow_month_ue").dt.year().cast(pl.Utf8)+pl.lit("Q")+pl.col("inflow_month_ue").dt.quarter().cast(pl.Utf8)).alias("inflow_quarter_ue"))

        ##  characteristics of last employment/employer
        last_job_data = (
            pl.scan_csv(os.path.join(input_dir, ind_occ_file), separator="\t", null_values=r"\N")
            .select(["persnr", "monat", "zuletzt_beruf", "isco5", "erfahrung", "funktion", "qualifikation", "noga6_letztag"])
            .with_columns(pl.date(year=pl.col("monat").cast(pl.Utf8).str.slice(0, 4).cast(pl.Int64), month=pl.col("monat").cast(pl.Utf8).str.slice(4, 2).cast(pl.Int64), day=1).alias("month"))
            .filter(pl.col("zuletzt_beruf")=="Y")
            .drop("zuletzt_beruf")
            .rename({"persnr": "pid"})
            .sort("pid", "month")
            .group_by("pid", "month").last()
            .sort("pid", "month")
            .with_columns((pl.col("noga6_letztag")//10000).alias("last_employer_noga2d"))
            .drop("noga6_letztag")
            .with_columns((pl.col("isco5")//10).alias("isco4d"))
            .drop("isco5")
            .with_columns(pl.col(c).cast(pl.Int64).replace_strict(read_labels(c,"stes_berufsdaten") ) for c in ["erfahrung", "funktion", "qualifikation"])
            .collect()
                       )
        covs_at_inflow = covs_at_inflow.join(last_job_data, left_on=["pid", "inflow_month_ue"], right_on=["pid", "month"], how="left", validate="1:1")
        del last_job_data
        covs_at_inflow = covs_at_inflow.drop("monat", "pid")
        covs_at_inflow = covs_at_inflow.sort(["spell_id_ue", "inflow_month_ue"])
        # null_count_check = covs_at_inflow.group_by("spell_id_ue").agg(pl.all().null_count())
        # null_count_check = null_count_check.drop("spell_id_ue")
        # null_count_check = null_count_check.sum()

        # experience, skill profile and role of last employment
        for variable, (value_dict, var_label) in {"erfahrung":(EXPERIENCE_LAST_OCC_VALUE_DICT, "experience"), "funktion":(ROLE_LAST_OCC_VALUES_DICT, "role"), "qualifikation":(QUAL_LAST_OCC_VALUES_DICT, "qualification")}.items():
            covs_at_inflow = covs_at_inflow.with_columns(pl.col(variable).replace_strict(value_dict).alias(f"last_occ_{var_label}"))
            covs_at_inflow = covs_at_inflow.drop(variable)
        del variable, value_dict, var_label

        covs_at_inflow = covs_at_inflow.with_columns(pl.when(pl.col("last_occ_qualification")=="Skilled").then(True).otherwise(False).alias("last_occ_skilled"))
        covs_at_inflow = covs_at_inflow.drop("last_occ_qualification")

        # occupation-specific information
        last_occ = covs_at_inflow.select("spell_id_ue", "inflow_month_ue", "isco4d")
        last_occ = last_occ.with_columns(pl.col("inflow_month_ue").dt.year().alias("inflow_year_ue"))

        # - Digital skills among O*NET
        # onet_digi_skill_avg = pl.read_parquet(os.path.join(input_dir, "..", "onet", "avg_digi_skills_onet.parquet"))
        # onet_digi_skill_avg = onet_digi_skill_avg.with_columns(pl.col("isco4d").cast(pl.Int64).alias("isco4d"))
        # last_occ = last_occ.join(onet_digi_skill_avg, left_on=["isco4d", "inflow_year_ue"], right_on=["isco4d", "year"], how="left", validate="m:1")
        # missing_digi_skill_avg = [isco for isco in last_job_data.filter(pl.col("avg_importance_onet_digi_skills").is_null())["isco4d"].unique().to_list() if isco is not None]
        # del onet_digi_skill_avg

        # - AMS digital competencies (ISCO 4-digit) // - routine-task intensity (ISCO 4-digit)
        def isco_lookup(codes: pl.DataFrame, folder: str, indicator: str) -> pl.DataFrame:
            """One row per isco4d, with values from the most detailed ISCO level
            at which `indicator` is available (4 -> 3 -> 2 -> 1 digits)."""

            def read_level(level: int) -> pl.DataFrame:
                key = f"isco{level}d"
                return (
                    pl.read_csv(os.path.join(folder, f"{key}.csv"), infer_schema_length=None)
                    .rename(lambda c: c.replace("_last_occ", ""))
                    .filter(pl.col(indicator).is_not_null())
                    .unique(key, keep="first", maintain_order=True)
                    .select(
                        pl.col(key).alias("key"),
                        pl.exclude(r"^isco\dd$").name.prefix("last_occ_"),
                    )
                )

            return pl.concat(
                [
                    codes
                    .with_columns((pl.col("isco4d") // 10 ** (4 - level)).alias("key"))
                    .join(read_level(level), on="key", how="inner")
                    .drop("key")
                    for level in (4, 3, 2, 1)
                ],
                how="diagonal_relaxed",
            ).unique("isco4d", keep="first", maintain_order=True)

        raw_dir = os.path.join(os.getcwd(), "data", "raw")
        isco_codes = last_occ.select("isco4d").unique().drop_nulls()

        for folder, indicator in [
            ("ams_digicomp", "digi_comp_overall"),
            ("isco_to_routine_classification", "non_routine_analytic"),
        ]:
            last_occ = last_occ.join(
                isco_lookup(isco_codes, os.path.join(raw_dir, folder), indicator),
                on="isco4d",
                how="left",
                validate="m:1",
            )

        # - ISCO 1-digit code of last occupation in last employment
        last_occ = last_occ.with_columns((pl.col("isco4d")//1000).alias("isco1d"))
        last_occ = last_occ.with_columns(pl.col("isco1d").replace_strict(ISCO1D_VALUES_DICT, return_dtype=pl.String).alias("last_occ_isco1d"))

        last_occ = last_occ.with_columns(
            pl.when(pl.col("isco1d").is_null()).then(pl.lit("Unclassified"))
            .when(pl.col("isco1d")==9).then(pl.lit("Skill Level 1 and 2"))
            .when(pl.col("isco1d").is_in([4,5,6,7,8, 9])).then(pl.lit("Skill Level 1 and 2"))
            .when(pl.col("isco1d")==3).then(pl.lit("Skill Level 3"))
            .when(pl.col("isco1d") == 2).then(pl.lit("Skill Level 4"))
            .when(pl.col("isco1d") == 1).then(pl.lit("Skill Levels 3 and 4"))
            .when(pl.col("isco1d") == 0).then(pl.lit("Skill Levels 1, 2 and 4"))
            .otherwise(pl.lit("Unclassified"))
            .alias("last_occ_isco_skill_level")
        )

        # average yearly gross wages based on SLSF 2021-2023
        slfs_wages = pl.read_csv(os.path.join(input_dir, "..", "slfs", "avg_yearly_gross_wages_isco4d.csv"))
        last_occ = last_occ.join(slfs_wages, on="isco4d", how="left", validate="m:1")
        del slfs_wages
        last_occ = last_occ.drop("isco1d", "isco4d", "inflow_month_ue", "inflow_year_ue")
        covs_at_inflow = covs_at_inflow.join(last_occ, on="spell_id_ue", how="left")
        del last_occ

        # employment degree of last employment
        asal_master_data = (
            pl.scan_csv(os.path.join(input_dir, ind_occ_file), separator="\t", null_values=r"\N")
            .select("persnr", "monat", "beschäftigungsgrad_vorher")
            .rename({"persnr": "pid",  "beschäftigungsgrad_vorher": "last_job_emp_degree"})
            .with_columns(pl.date(year=pl.col("monat").cast(pl.Utf8).str.slice(0, 4).cast(pl.Int64), month=pl.col("monat").cast(pl.Utf8).str.slice(4, 2).cast(pl.Int64), day=1).alias("month"))
            .drop("monat")
            .group_by("pid", "month").max()
            .collect()
        )
        inflows = InflowsIntoUnemployment().return_selected_inflows().select("spell_id_ue", "pid", "month", "inflow_month_ue")
        asal_master_data = inflows.join(asal_master_data, on=["pid", "month"], how="left", validate="1:1")
        del inflows
        asal_master_data = asal_master_data.with_columns(pl.col("last_job_emp_degree").backward_fill().forward_fill().over("spell_id_ue"))
        asal_master_data = asal_master_data.filter(pl.col("month")==pl.col("inflow_month_ue"))
        asal_master_data = asal_master_data.select("spell_id_ue", "last_job_emp_degree")
        covs_at_inflow = covs_at_inflow.join(asal_master_data, on="spell_id_ue", how="left")
        covs_at_inflow = covs_at_inflow.drop("isco4d")

        # sector-specific information
        # # - NOGA one-digit code of last employer's sector
        # NOGA sector
        covs_at_inflow = covs_at_inflow.with_columns(
            pl.when((pl.col("last_employer_noga2d")>=1) & (pl.col("last_employer_noga2d")<=3)).then(pl.lit("Primary Sector: Agriculture and Fishery"))
            .when((pl.col("last_employer_noga2d")>=5) & (pl.col("last_employer_noga2d")<=43)).then(pl.lit("Secondary Sector: Industry"))
            .when((pl.col("last_employer_noga2d")>=45) & (pl.col("last_employer_noga2d")<=98)).then(pl.lit("Tertiary Sector: Services"))
            .otherwise(pl.lit("Missing"))
            .alias("last_employer_noga_sector")
        )

        # - low/high tech manufacturing; (less) knowledge-intensive service sector (based on NOGA 2-digit code of last employer's sector)
        noga2tech_class = pl.read_csv(os.path.join(input_dir, "..", "noga_to_tech_intensity_classification", "noga2d.csv"))
        noga2tech_class = noga2tech_class.rename({"noga_2":"noga2d", "sector_skill":"last_employer_sector_classification"})
        noga2tech_class = noga2tech_class.unique()
        covs_at_inflow = covs_at_inflow.join(noga2tech_class, left_on="last_employer_noga2d", right_on="noga2d", how="left", validate="m:1")
        del noga2tech_class
        covs_at_inflow = covs_at_inflow.with_columns(pl.when(pl.col("last_employer_sector_classification").is_in(["High-tech manufacturing", "Less Knowledge Intensive Services", "Low-tech manufacturing", "Knowledge Intensive Services"])).then(pl.col("last_employer_sector_classification")).otherwise(pl.lit("Unclassified")).alias("last_employer_sector_classification"))

        os.makedirs(output_dir, exist_ok=True)
        covs_at_inflow.write_csv(os.path.join(output_dir, "covs_at_inflow.csv"))

    return fetch()

# data fetching function
def fetch_covariate_data(month_in_ue_spell:int) -> pl.DataFrame:
    print(f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} --- Fetching covariate data at inflow")
    covs_at_inflow = fetch_or_generate_covs_at_inflow()

    print(f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} --- Fetching covariate data for month {month_in_ue_spell} in unemployment spell")
    print(f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} --- Baseline variables")
    month_specific_covs = fetch_or_generate_baseline_variables(month_in_ue_spell=month_in_ue_spell)
    print(f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} --- Benefit variables")
    month_specific_covs = month_specific_covs.join(fetch_or_generate_benefit_variables(month_in_ue_spell=month_in_ue_spell), how="left", on="spell_id_ue", validate="1:1")
    print(f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} --- Consultation variables")
    month_specific_covs = month_specific_covs.join(fetch_or_generate_consultation_variables(month_in_ue_spell=month_in_ue_spell), how="left", on="spell_id_ue", validate="1:1")
    print(f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} --- Individual prospective occupational variables")
    month_specific_covs = month_specific_covs.join(fetch_or_generate_prospective_occ_variables(month_in_ue_spell=month_in_ue_spell), how="left", on="spell_id_ue", validate="1:1")
    print(f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} --- Labor market history variables")
    month_specific_covs = month_specific_covs.join(fetch_or_generate_labor_market_history_variables(month_in_ue_spell=month_in_ue_spell), how="left", on="spell_id_ue", validate="1:1")
    print(f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} --- Macro variables")
    month_specific_covs = month_specific_covs.join(fetch_or_generate_labor_market_macro_variables(month_in_ue_spell=month_in_ue_spell), how="left", on="spell_id_ue", validate="1:1")
    print(f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} --- Regional variables")
    month_specific_covs = month_specific_covs.join(fetch_or_generate_regional_variables(month_in_ue_spell=month_in_ue_spell), how="left", on="spell_id_ue", validate="1:1")
    print(f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} --- Sanction variables")
    month_specific_covs = month_specific_covs.join(fetch_or_generate_sanction_variables(month_in_ue_spell=month_in_ue_spell), how="left", on="spell_id_ue", validate="1:1")
    # print(f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} --- Search effort variables")
    # month_specific_covs = month_specific_covs.join(fetch_or_generate_search_effort_variables(month_in_ue_spell=month_in_ue_spell, temp_dir=temp_dir, eval_start_year=eval_start_year, eval_end_year=eval_end_year, months_before_inflow_into_ue=months_before_inflow_into_ue), how="left", on="spell_id_ue", validate="1:1")

    covariates = month_specific_covs.join(covs_at_inflow, on="spell_id_ue", how="left", validate="1:1")

    return covariates

