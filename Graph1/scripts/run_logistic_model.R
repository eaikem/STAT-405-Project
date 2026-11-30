#!/usr/bin/env Rscript
# Fit the fixed model, run one PLR test per worker, and combine results.
source_file <- if(sys.nframe() > 0L) sys.frame(1)$ofile else NULL
sa <- grep("^--file=",commandArgs(),value=TRUE)
if(is.null(source_file) && length(sa)) source_file <- sub("^--file=","",sa[1])
here <- if(!is.null(source_file)) dirname(normalizePath(source_file)) else getwd()
source(file.path(here,"model_helpers.R"))

blocks <- function(nm) list(
  smart5_nonzero=which(nm %in% c("smart5_nonzero","ix_smart5_smart197")),
  age_basis=grep("^age_basis",nm),
  temperature_5c=which(nm=="temperature_5c"),
  smart197_nonzero=which(nm %in% c("smart197_nonzero","ix_smart5_smart197")),
  smart198_nonzero=which(nm=="smart198_nonzero"))
block_df <- c(smart5_nonzero=2L,age_basis=3L,temperature_5c=1L,smart197_nonzero=2L,smart198_nonzero=1L)
new_dir <- function(p) {
  if(dir.exists(p) && length(list.files(p,all.files=TRUE,no..=TRUE))) stop("Output exists: ",p)
  dir.create(p,recursive=TRUE,showWarnings=FALSE)
}
fit_stage <- function(out) {
  new_dir(out); ad <- file.path(out,"aggregate");dir.create(ad);dir.create(file.path(out,"private"))
  cfg <- jsonlite::fromJSON("hdd_models.json")
  d <- read_cohort("cohort.csv.gz")
  d <- d[d$baseline_eligible==1 & d$model %in% cfg$allowed_models,,drop=FALSE]
  good <- valid_predictors(d,raw_names);stopifnot(all(good==(d$complete_five_raw==1)))
  d <- d[good & d$integrity_excluded==0 & !is.na(d$y),,drop=FALSE]
  stopifnot(nrow(d)==317590,sum(d$y)==1207,length(unique(d$model))==45)
  d$hdd_group <- d$model
  if(length(cfg$factor_group)) for(m in names(cfg$factor_group)) d$hdd_group[d$model==m] <- cfg$factor_group[[m]]
  d$hdd_group <- factor(d$hdd_group,levels=sort(unique(d$hdd_group)))
  d$smart5_nonzero <- as.integer(d$smart_5_raw>0)
  d$smart197_nonzero <- as.integer(d$smart_197_raw>0)
  d$smart198_nonzero <- as.integer(d$smart_198_raw>0)
  d$power_on_10000h <- d$smart_9_raw/10000;d$temperature_5c <- (d$smart_194_raw-35)/5
  form <- reformulate(c(base_terms,"ix_smart5_smart197"),response="y",env=.GlobalEnv)
  s <- c(list(status="running",method="Firth logistic",formula=paste(deparse(form),collapse=" "),
    data_period="2026 Q2",baseline="2026-04-01",outcome_start="2026-04-02",outcome_end="2026-06-30",
    selection="Fixed exploratory model selected in the earlier interaction analysis; inference is not selection-adjusted",
    hdd_levels=levels(d$hdd_group),initialization="All coefficients zero",
    preprocessing="Reuses audited cohort; re-applies complete-five and outcome filters"),count_rows(d))
  write.csv(factor_counts(d),file.path(ad,"factor_counts.csv"),row.names=FALSE)
  write_json(export_support(d,ad),file.path(ad,"support_summary.json"))
  tr <- jsonlite::fromJSON("age_spline_basis.json");write_json(tr,file.path(ad,"age_spline_basis.json"))
  g <- aggregate(rep(1,nrow(d)),by=d[c("y","smart5_nonzero","power_on_10000h","temperature_5c","smart197_nonzero","smart198_nonzero","hdd_group")],FUN=sum)
  names(g)[ncol(g)] <- "frequency"
  stopifnot(sum(g$frequency)==s$n,sum(g$frequency*g$y)==s$events)
  g <- add_interaction_design(g,tr);rm(d);invisible(gc())
  mm <- model.matrix(form,g);s$design <- design_check(mm,g$frequency)
  stopifnot(s$design$full_rank,ncol(mm)==53)
  ctl <- logistf.control(maxit=100,maxhs=0,maxstep=5,lconv=1e-7,gconv=1e-6,xconv=1e-6,collapse=FALSE)
  w <- checked_fit(form,g,rep(0,ncol(mm)),ctl);f <- w$fit
  s$fit_diagnostics <- w$diagnostics;rm(mm);invisible(gc())
  b <- coef(f);se <- sqrt(diag(vcov(f)))
  write.csv(data.frame(term=names(b),coefficient=unname(b),standard_error=unname(se),
    coefficient_ci95_low=unname(b-qnorm(.975)*se),coefficient_ci95_high=unname(b+qnorm(.975)*se)),
    file.path(ad,"model_coefficients.csv"),row.names=FALSE)
  write.csv(vcov(f),file.path(ad,"model_covariance.csv"))
  selected_contrasts(f,ad)
  ix <- test_indices(f,which(names(b)=="ix_smart5_smart197"),"ix_smart5_smart197",1L,ctl,s$n,s$events)
  stopifnot(ix$row$valid);write.csv(ix$row,file.path(ad,"interaction_test.csv"),row.names=FALSE)
  s$interaction_warnings <- ix$warnings;s$status <- "ok"
  write_json(s,file.path(ad,"model_summary.json"))
  # Preserve the weighted model frame for all worker tests.
  environment(f$formula) <- .GlobalEnv
  saveRDS(list(fit=f,control=ctl,n=s$n,events=s$events),file.path(out,"private","fit_state.rds"),compress=TRUE)
  writeLines(capture.output(sessionInfo()),file.path(ad,"session_info.txt"))
}
test_stage <- function(term,out,state="fit_state.rds") {
  stopifnot(term %in% names(block_df));new_dir(out)
  st <- readRDS(state);f <- st$fit
  ix <- blocks(names(coef(f)))[[term]]
  z <- test_indices(f,ix,term,block_df[[term]],st$control,st$n,st$events)
  stopifnot(z$row$valid)
  write.csv(z$row,file.path(out,"result.csv"),row.names=FALSE)
  write_json(list(term=term,warnings=z$warnings,fit_md5=unname(tools::md5sum(state)),
    coefficient_names_tested=names(coef(f))[ix]),file.path(out,"test_metadata.json"))
}
merge_stage <- function(out) {
  new_dir(out)
  terms <- names(block_df)
  tabs <- lapply(terms,function(t) read.csv(file.path(paste0("test_",t),"result.csv")))
  tab <- do.call(rbind,tabs)
  meta <- lapply(terms,function(t) jsonlite::fromJSON(file.path(paste0("test_",t),"test_metadata.json")))
  stopifnot(identical(as.character(tab$term),terms),all(tab$valid),all(tab$df_difference==block_df),
    all(tab$n_full==317590),all(tab$n_restricted==317590),all(tab$events==1207),
    length(unique(vapply(meta,`[[`,character(1),"fit_md5")))==1L,
    all(vapply(meta,function(m) length(m$warnings)==0L,logical(1))))
  tab$bh_family_size <- 5L;tab$bh_q_value <- p.adjust(tab$p_value,"BH")
  tab$null <- "This SMART main term and any interaction containing it are jointly zero"
  stopifnot(all(file.copy(list.files("aggregate",full.names=TRUE),out)))
  write.csv(tab,file.path(out,"feature_tests.csv"),row.names=FALSE)
  prev <- read.csv("reference/feature_tests.csv")
  prev <- prev[match(tab$term,prev$term),]
  bc <- read.csv(file.path(out,"model_coefficients.csv"));old <- read.csv("reference/model_coefficients.csv")
  old <- old[match(bc$term,old$term),]
  or <- read.csv(file.path(out,"adjusted_odds_ratios.csv"));po <- read.csv("reference/adjusted_odds_ratios.csv")
  po <- po[match(or$contrast,po$contrast),]
  delta <- list(max_absolute_coefficient_difference=max(abs(bc$coefficient-old$coefficient)),
    max_absolute_lr_difference=max(abs(tab$lr_statistic-prev$lr_statistic)),
    max_absolute_log10_p_difference=max(abs(log10(tab$p_value)-log10(prev$p_value))),
    max_relative_OR_and_CI_difference=max(abs(as.matrix(or[c("odds_ratio","ci95_low","ci95_high")])/as.matrix(po[c("odds_ratio","ci95_low","ci95_high")])-1)))
  stopifnot(delta$max_absolute_coefficient_difference<1e-4,delta$max_absolute_lr_difference<1e-4,
    delta$max_absolute_log10_p_difference<1e-4,delta$max_relative_OR_and_CI_difference<1e-4)
  write_json(c(list(status="passed",independent_tests=5L,shared_fit_md5=meta[[1]]$fit_md5,
    checks="Same cohort, model, weighted frame and full-design penalty; BH only after gather; agrees with serial reference"),delta),
    file.path(out,"parallel_verification.json"))
}
if(sys.nframe()==0L) {
  a <- commandArgs(trailingOnly=TRUE);stopifnot(length(a)>=2L)
  if(a[1]=="fit") fit_stage(a[2]) else if(a[1]=="test") {
    stopifnot(length(a)==3L);test_stage(a[2],a[3])
  } else if(a[1]=="merge") merge_stage(a[2]) else stop("Unknown stage")
}
