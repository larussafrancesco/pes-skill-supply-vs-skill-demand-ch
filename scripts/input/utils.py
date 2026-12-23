import polars as pl
import os

input_dir = os.path.join(os.getcwd(), "data", "raw")
label_dir = os.path.join(os.getcwd(), "data", "value_labels")

def inflation_adjustment(data:pl.DataFrame, variable:str, base_month: str = "2026m11"):
    """Deflate `variable` to prices of `base_month` (format 'YYYYmMM') using the LIK."""
    year, month = (int(x) for x in base_month.lower().split("m"))

    lik = pl.read_excel(os.path.join(input_dir, "fso", "cc-d-05.02.08.xlsx"), sheet_name="Index_m", read_options={"header_row": 2}, schema_overrides={"__UNNAMED__11":pl.Utf8, "__UNNAMED__12":pl.Utf8})
    lik= lik.select("Originalbasen / Bases originales", "__UNNAMED__11")
    lik.columns = ["month", "index_20201201"]
    lik = lik.filter(pl.col("month")!="Datum / Date")
    lik = lik.filter(pl.col("index_20201201").is_not_null())

    # month: string or datetime depending on how the Excel cells were read
    month_expr = (
        pl.col("month").str.slice(0, 10).str.to_date("%Y-%m-%d")
        if lik.schema["month"] == pl.Utf8
        else pl.col("month").cast(pl.Date)
    )
    lik = lik.with_columns(
        month_expr.dt.truncate("1mo").alias("month"),
        pl.col("index_20201201").cast(pl.Float64),
    )
    base = lik.filter(
        (pl.col("month").dt.year() == year) & (pl.col("month").dt.month() == month)
    )
    base_val = base["index_20201201"].item()

    lik = lik.select(
        pl.col("month"),
        (pl.col("index_20201201") / base_val * 100).alias("index"),
    )

    data = data.join(lik, on="month", how="left", validate="m:1")
    data = data.with_columns(((pl.col(variable)*100)/pl.col("index")).round(2)).drop("index")

    return data

def read_labels(c: str, folder:str) -> dict:
    """Code -> label mapping from the first two columns (c, label)."""
    path = os.path.join(label_dir, folder, f"{c}.csv")
    return dict(pl.read_csv(path, columns=[0, 1]).iter_rows())
