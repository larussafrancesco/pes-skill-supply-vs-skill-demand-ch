import polars as pl
import os
from typing import Tuple

class InflowsIntoUnemployment():
    def __init__(self, eval_window:Tuple["str", "str"]=("2021m1", "2025m12"), data_dir:str = os.path.join(os.getcwd(), "data", "processed", "ue_inflows.csv")):
        self.eval_start_year = int(eval_window[0][:4])
        self.eval_end_year = int(eval_window[1][:4])
        self.eval_start_month = int(eval_window[0][5:6])
        self.eval_end_month = int(eval_window[1][5:6])
        self.data_dir = data_dir

    def return_full_inflows(self, lazy_mode:bool = False, collapse:bool = False):
        data = pl.scan_csv(os.path.join(self.data_dir))

        data = data.with_columns(
            pl.date(
                pl.col(c).str.slice(0, 4).cast(pl.Int32),
                pl.col(c).str.slice(5).cast(pl.Int8),
                1,
            ).alias(c)
            for c in ["month", "inflow_month_ue", "outflow_month_ue"]
        )
        for dv in ["month", "inflow_month_ue"]:
            data = data.filter((pl.col(dv)>=pl.date(self.eval_start_year, self.eval_start_month, 1)) & (pl.col(dv)<pl.date(self.eval_end_year, self.eval_end_month, 31)))

        data = data.with_columns(pl.col(c).cast(pl.Boolean()) for c in ["temp_earnings", "temp_earnings_before", "uib_receipt"])

        if not lazy_mode:
            data = data.collect()

        data = data.sort("spell_id_ue", "month")

        if collapse:
            data = data.group_by("spell_id_ue", "pid", "spell_no_ue", "ue_duration", "inflow_month_ue", "outflow_month_ue").all()

        data = data.sort("spell_id_ue")

        return data

    def return_selected_inflows(self, lazy_mode:bool = False, collapse:bool = False):
        data = self.return_full_inflows(lazy_mode=lazy_mode, collapse=collapse)
        data = data.filter(pl.col("uib_receipt")).drop("uib_receipt")

        return data