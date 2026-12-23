global project_dir "Q:\Arbeitsmarktökonomie\Data-Projekte\Training\pes-training-skill-eval"
global input_dir  "$project_dir\data\processed"
global output_dir "$project_dir\data\processed"

import delimited "$input_dir\ue_inflows.csv", clear stringcols(_all)
destring _all, replace 

foreach v of varlist inflow_month_ue month outflow_month_ue {
	gen _`v' =  monthly(`v', "YM")
	format _`v' %tm
	drop `v'
	rename _`v' `v'
}

tempfile inflows
save `inflows', replace

**# UI BENEFIT RECEIPT/NO WAGE SUBSIDIES
import delimited "$project_dir/data/raw/asal_202101-202601.csv", delimiter(tab) bindquote(strict) varnames(1) stripquote(yes) clear 
keep persnr monat btr_taggeld btr_zv zv_ersatzeinkommen
sort persnr monat

gen month = ym(floor(monat/100), mod(monat, 100))
format month %tm
drop monat

collapse (sum) btr_taggeld btr_zv zv_ersatzeinkommen , by(persnr month)
rename persnr pid

rename (btr_taggeld btr_zv zv_ersatzeinkommen) (uib_gross wage_subsidy temp_inc)

merge 1:1 pid month using `inflows', nogen
drop if missing(outflow_month_ue)

foreach v of varlist uib_gross wage_subsidy temp_inc {
	replace `v' = 0 if missing(`v')
	bysort spell_id_ue (month): gen cum_sum_`v' = sum(`v')
}

sort pid month

tempfile intermed
save `intermed', replace

import delimited "$project_dir\data\raw\zv_asal_202101-202512.csv", bindquote(strict) varnames(1) stripquote(yes) clear 
keep persnr monat 

gen month = ym(floor(monat/100), mod(monat, 100))
format month %tm
drop monat

duplicates drop

gen temp_job = 1

rename persnr pid

merge 1:1 pid month using `intermed', nogen

drop if missing(inflow_month_ue)

sort pid month

replace temp_job = 0 if missing(temp_job)
bysort spell_id_ue (month): gen _aux = sum(temp_job)

drop temp_job
gen temp_job = (_aux>=1)
drop _aux
gen temp_earnings = (cum_sum_temp_inc>0 | cum_sum_wage_subsidy>0 | temp_job==1)
bysort spell_id_ue (month): gen te_cum = sum(temp_earnings == 1)
by spell_id_ue: gen byte temp_earnings_before = (_n > 1 & te_cum[_n-1] > 0)
drop te_cum

egen uib_sum = sum(uib_gross), by(spell_id_ue)
gen uib_receipt = (uib_sum>0)
drop uib_sum

keep spell_id_ue spell_id_ue pid spell_no_ue month month_in_ue_spell inflow_month_ue outflow_month_ue ue_duration cum_sum_* temp_earnings temp_earnings_before uib_receipt

sort pid spell_id_ue month_in_ue_spell
tostring pid spell_id_ue, replace format(%20.0f)
export delimited "$output_dir\ue_inflows.csv", replace

