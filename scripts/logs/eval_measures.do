global project_dir "Q:\Arbeitsmarktökonomie\Data-Projekte\Training\pes-training-skill-eval"
global input_dir  "$project_dir\data\processed"
global output_dir "$project_dir\logs"

import delimited "$input_dir\eval_training_measures.csv", clear

gen _inflow_month = monthly(inflow_month_ue, "YM")
format _inflow_month %tm
drop inflow_month
rename _inflow_month inflow_month

gen yq = qofd(dofm(inflow_m))
format yq %tq

gen yh = hofd(dofm(inflow_m))
format yh %th


gen ue_bin = irecode(month_in_ue_spell, 3, 6, 12) + 1 if !missing(month_in_ue_spell)
label define ue_bin 1 "1-3" 2 "4-6" 3 "7-12" 4 "13+", replace
label values ue_bin ue_bin

* 0) Overall participation numbers
log using "$output_dir\tab_type_by_after_bc.log", replace text
tab type after_bc
log close

* 1) Quarter x month in UE spell
capture log close
log using "$output_dir\tab_type_by_quarter.log", replace text

levelsof yq, local(quarters)
foreach q of local quarters {
    local qlab : display %tq `q'
    display _n as text "{hline 40}" _n as result "Quarter: `qlab'"
    tab type month_in_ue_spell if yq == `q'
}

log close

* 2) Half-year x UE bin
log using "$output_dir\tab_type_by_halfyear.log", replace text

levelsof yh, local(halves)
foreach h of local halves {
    local hlab : display %th `h'
    display _n as text "{hline 40}" _n as result "Half-year: `hlab'"
    tab type ue_bin if yh == `h'
}

log close