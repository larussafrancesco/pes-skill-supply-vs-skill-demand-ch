global project_dir "Q:\Arbeitsmarktökonomie\Data-Projekte\Training\pes-training-skill-eval"
global input_dir  "$project_dir\data\raw"
global output_dir "$project_dir\data\processed"

import delimited "$input_dir\stes_202101-202601.csv", clear encoding("utf-8")
duplicates drop persnr stes_id monat, force
keep persnr stes_id monat f01_stes f01_stes_al alo_dauer stes_dauer

gen month = ym(floor(monat/100), mod(monat, 100))
format month %tm
drop monat

tempfile orig
save `orig', replace

**# DEREGISTRATION FLAG
gen deres = (f01_stes==0 & f01_stes_al==0)
collapse (max) deres, by(stes_id)

merge 1:m stes_id using `orig', nogen
save `orig', replace


**# INFORMATION ON JOB SEEKING SPELLS
keep if f01_stes==1
collapse (min) inflow_month_js=month (min) min_js_dur = stes_dauer (max) max_js_dur = stes_dauer (first) persnr, by(stes_id)
keep if min_js_dur<=31 // <=31 --> new inflows (no stock)
drop min_js_dur

sort persnr inflow_month_js
bysort persnr: gen spell_no_js = _n
drop persnr

merge 1:m stes_id using `orig', nogen

drop if missing(inflow_month_js) // no stock, only inflows

bysort stes_id: egen outflow_month_js = max(cond(max_js_dur == stes_dauer, month, .))
replace outflow_month_js = outflow_month_js + 1
format outflow_month_js %tm
replace outflow_month_js = . if deres==0 // no deregistration = no outflow from job seeking spell
drop if outflow_month_js==month

drop max_js_dur stes_dauer

save `orig', replace

**# INFORMATION ON UNEMPLOYMENT SPELLS
keep if f01_stes_al==1

collapse (first) persnr (min) inflow_month_ue=month (min) min_ue_dur=alo_dauer (max) max_ue_dur=alo_dauer, by(stes_id)
drop if min_ue_dur>31 // <=31 --> new inflows (no stock)
drop min_ue_dur

sort persnr inflow_month_ue
gen spell_id_ue = _n

bysort persnr (inflow_month_ue): gen spell_no_ue = _n

merge 1:m stes_id persnr using `orig', nogen
sort persnr stes_id month

drop if missing(inflow_month_ue) // only search spell, no unemployment spell

bysort spell_id_ue: egen outflow_month_ue = max(cond(max_ue_dur == alo_dauer, month, .))
replace outflow_month_ue = outflow_month_ue + 1
format outflow_month_ue %tm

drop alo_dauer max_ue_dur

gen month_in_ue_spell = month - inflow_month_ue + 1 if inrange(month, inflow_month_ue, outflow_month_ue)
replace month_in_ue_spell = . if month==outflow_month_ue
drop if missing(month_in_ue_spell)
bysort spell_id_ue: egen ue_duration = max(month_in_ue_spell)


**# FINALIZE
rename (stes_id persnr) (spell_id_js pid)

bysort spell_id_js (month): gen month_in_js_spell = _n if month>=inflow_month_js & month<=outflow_month_js
egen js_duration = max(month_in_js_spell), by(spell_id_js)
replace js_duration = . if month>outflow_month_js


foreach v of varlist inflow_month_ue spell_no_ue outflow_month_ue ue_duration {
    replace `v' = . if missing(month_in_ue_spell)
}

egen aux = max(month), by(spell_id_ue)
format aux %tm

gen _no_outflow_ue = (deres==0 & f01_stes_al==1 & month==aux) // registered unemployed in last month --> no outflow
drop aux

egen no_ue_outflow = sum(_no_outflow_ue), by(spell_id_ue)
drop _no_outflow_ue

replace outflow_month_ue = . if no_ue_outflow==1
replace ue_duration = . if no_ue_outflow==1
drop no_ue_outflow

tostring spell_id_js spell_id_ue pid, replace format(%20.0f)

tempfile processed
save `processed', replace

**# SAVE
keep pid month month_in_js_spell spell_id_js spell_no_js inflow_month_js outflow_month_js js_duration
export delimited "$output_dir\js_inflows.csv", replace

use `processed', clear
keep pid month month_in_ue_spell spell_id_ue spell_no_ue inflow_month_ue outflow_month_ue ue_duration
drop if missing(inflow_month_ue)
sort pid spell_id_ue month_in_ue_spell
export delimited "$output_dir\ue_inflows.csv", replace

