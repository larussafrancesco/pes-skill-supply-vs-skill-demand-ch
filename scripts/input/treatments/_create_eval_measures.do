global project_dir "Q:\Arbeitsmarktökonomie\Data-Projekte\Training\pes-training-skill-eval"
global input_dir  "$project_dir\data\processed"
global output_dir "$project_dir\data\processed"

import delimited "$input_dir\ue_inflows.csv", clear stringcols(_all)
destring _all, replace
keep if uib_receipt==1

keep pid spell_id_ue inflow_month_ue month month_in_ue_spell temp_earnings temp_earnings_before

foreach v of varlist inflow_month_ue month {
	gen _`v' =  monthly(`v', "YM")
	format _`v' %tm
	drop `v'
	rename _`v' `v'
}

tempfile eval_inflows
save `eval_inflows', replace

import delimited "$project_dir/data/raw/amm_avam_202101-202601.csv", clear

foreach v of varlist dat_zuweisung_von teilnahme_von teilnahme_bis {
    gen _`v' = mdy(mod(floor(`v'/100), 100), mod(`v', 100), floor(`v'/10000))
    format _`v' %tdCCYYNNDD
    drop `v'
    rename _`v' `v'
}

gen participation_date = min(dat_zuweisung_von, teilnahme_von)
format participation_date %tdCCYYNNDD

gen month = mofd(participation_date)
format month %tm

keep persnr txl_titel durchfuehrungsort participation_date teilnahme_bis month kb_art_asal
rename (persnr txl_titel durchfuehrungsort kb_art_asal teilnahme_bis) (pid title provider type end_date)

sort pid month

recode type (-2=16)

joinby pid month using `eval_inflows', unmatched(master)
drop _merge
keep if !missing(spell_id_ue)
drop if missing(participation_date)
drop pid

tempfile all_measures
save `all_measures', replace

**# EVALUATED MEASURES
keep if inlist(type, 4, 6, 7,8,9,10,11,15,16) // 14: houskeeping, cleasing not evaluated, since very low number of observations

// keep if month_in_ue_spell<=6

// keep if month<=tm(2025m1)

egen first_measure_date = min(participation_date), by(spell_id_ue)
format first_measure_date %tdCCYYNNDD

* first measure within spell
keep if participation_date==first_measure_date
drop first_measure_date

* drop if no information
drop if title=="Keine Angaben"
drop if provider=="Keine Angaben"
drop if title==provider

* concatenate multiple measures, if they started on the same day
local sep " ;;; "

* full sort key -> same order in every run
sort spell_id_ue participation_date type title provider

* title, provider: all entries
foreach v in title provider {
    by spell_id_ue participation_date: gen strL `v's = `v' if _n == 1
    by spell_id_ue participation_date: replace `v's = `v's[_n-1] + "`sep'" + `v' if _n > 1
}

* type: unique entries only (sorted, so duplicates are adjacent)
by spell_id_ue participation_date: gen strL types = string(type) if _n == 1
by spell_id_ue participation_date: replace types = ///
    cond(type == type[_n-1], types[_n-1], types[_n-1] + "`sep'" + string(type)) if _n > 1

* keep the last row per spell x date = complete list
* (temp_earnings, temp_earnings_before are constant within spell x month -> preserved)
by spell_id_ue participation_date: keep if _n == _N

drop title provider type
rename (titles providers types) (title provider type)

tempfile eval_measures
save `eval_measures', replace

**# MEASURE BEFORE
use `all_measures', clear
keep type participation_date month spell_id_ue
rename (participation_date type) (participation_date_type_before type_before)

**# SPELLS W/O MEASURES BEFORE
* merge brings temp_earnings, temp_earnings_before of the evaluated measure from eval_measures
merge m:1 spell_id_ue using `eval_measures', nogen keep(match)
drop if participation_date<participation_date_type_before
gen _measure_before = (participation_date_type_before<participation_date)
egen n_measures_before = total(_measure_before), by(spell_id_ue)
egen measure_before    = max(_measure_before),   by(spell_id_ue)   // 0/1
drop _measure_before

save `all_measures', replace

keep if measure_before==0
keep spell_id_ue inflow_month_ue month_in_ue_spell month participation_date end_date title provider type temp_earnings temp_earnings_before measure_before
order spell_id_ue inflow_month_ue month_in_ue_spell month participation_date end_date title provider type temp_earnings temp_earnings_before measure_before
tempfile nomb
save `nomb', replace

**# SPELLS WITH MEASURES BEFORE
use `all_measures', clear

keep if measure_before==1
* keep the measures BEFORE the evaluated one
keep if participation_date_type_before<participation_date

levelsof type_before, local(type_before)
foreach t of local type_before {
    gen measure_type_before_`t' = (type_before==`t')
}

append using `nomb'

collapse (first) inflow_month_ue month_in_ue_spell participation_date end_date title provider type temp_earnings temp_earnings_before (max) measure_before measure_type_before_*, by(spell_id_ue)

replace measure_before = 1 if temp_earnings_before==1

foreach v of varlist measure_type_before_* {
	replace `v' = 0 if missing(`v')
}

drop if strpos(type, " ;;; ") // drop mixed type measures that started on the same date

replace type = subinstr(subinstr(type, "[", "", .), "]", "", .)
destring type, replace

lab var type "Admin label"
label define type_label 4 "Basic Compentences" 6 "IT Basic" 7 "IT Advanced" 8 "Business Admin Basic" 9 "Business Admin Advanced" 10 "Craft Classes Basic" 11 "Craft Classes Advanced" 15 "Health and Social Services" 16 "Other"
label values type type_label

local basic_program               2
local personality_course 3
local language_course             5
local practice_firm               12
local educ_internship             13
local temp_work                   50/65
local motivation_term             80
local prof_internship             90/93

foreach cat in basic_program personality_course language_course practice_firm educ_internship temp_work motivation_term prof_internship {
    gen byte before_`cat' = 0
    numlist "``cat''"
    foreach i in `r(numlist)' {
        capture confirm variable measure_type_before_`i'
        if !_rc replace before_`cat' = max(before_`cat', measure_type_before_`i')
    }
}

* temp_earnings = Zwischenverdienste
* temp_work = PvB
* foreach v of varlist temp_earnings temp_earnings_before before_prof_internship before_practice_firm before_motivation_term before_educ_internship {
*	drop if `v'==1
*	drop `v'
*}

drop measure_type_before_*
drop inflow_month_ue

rename before_* *_before

gen month = mofd(participation_date)
format month %tm

local var_names  spell_id_ue month month_in_ue_spell participation_date end_date title provider type temp_earnings temp_earnings_before measure_before basic_program_before personality_course_before language_course_before temp_work_before practice_firm_before educ_internship_before motivation_term_before prof_internship_before

local var_labels `" "UE spell ID" "Month of measure start" "Month in UE spell at measure start" "Measure start date" "Measure end date" "Measure title" "Measure provider" "Measure type (admin label)" "Temp earnings in participation month" "Temp earnings before participation month" "Any measure or temp earnings before" "Basic program before" "Personality course before" "Language course before" "Temp work (PvB) program before" "Practice firm before" "Educational internship before" "Motivation term before" "Professional internship before" "'

order `var_names'

local n : word count `var_names'
forvalues i = 1/`n' {
    local v : word `i' of `var_names'
    local l : word `i' of `var_labels'
    label var `v' "`l'"
}


label define boolean 0 "False" 1 "True"
foreach v of varlist temp_earnings *_before {
 label values `v' boolean
}

tostring spell_id_ue, replace format(%20.0f)
export delimited "$output_dir/eval_training_measures.csv", replace
