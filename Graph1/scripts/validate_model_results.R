#!/usr/bin/env Rscript
local_library <- Sys.getenv("GRAPH1_R_LIBRARY", "")
if(nzchar(local_library)) .libPaths(c(local_library, .libPaths()))
suppressPackageStartupMessages(library(jsonlite))
a <- commandArgs(trailingOnly=TRUE);out <- if(length(a)) a[1] else "results"
s <- fromJSON(file.path(out,"model_summary.json"));vfy <- fromJSON(file.path(out,"parallel_verification.json"))
stopifnot(s$status=="ok",vfy$status=="passed",s$n==317590,s$events==1207,length(s$hdd_levels)==45,
  s$design$columns==53,s$design$rank==53,length(unlist(s$fit_diagnostics$warnings))==0)
t <- read.csv(file.path(out,"feature_tests.csv"))
stopifnot(nrow(t)==5,all(t$valid),all(t$n_full==s$n),all(t$n_restricted==s$n),all(t$events==s$events),
  identical(t$df_difference,c(2L,3L,1L,2L,1L)),
  max(abs(log(t$p_value)-pchisq(t$lr_statistic,t$df_difference,lower.tail=FALSE,log.p=TRUE)))<1e-9,
  max(abs(t$bh_q_value-p.adjust(t$p_value,"BH")))<1e-12)
co <- read.csv(file.path(out,"model_coefficients.csv"));b <- setNames(co$coefficient,co$term)
v <- as.matrix(read.csv(file.path(out,"model_covariance.csv"),row.names=1,check.names=FALSE))
stopifnot(length(b)==53,identical(names(b),rownames(v)),identical(names(b),colnames(v)),
  max(abs(v-t(v)))<1e-10,min(eigen(v,symmetric=TRUE,only.values=TRUE)$values)>0,
  max(abs(sqrt(diag(v))-co$standard_error))<1e-10)
cv <- read.csv(file.path(out,"adjusted_odds_ratios.csv"))
vectors <- rbind(c(1,0,0),c(1,0,1),c(0,1,0),c(0,1,1),c(0,0,1),c(0,0,0),c(1,0,0),c(0,1,0),c(1,1,1))
ix <- c("smart5_nonzero","smart197_nonzero","ix_smart5_smart197")
stopifnot(nrow(cv)==9)
for(i in seq_len(9)) {
  z <- vectors[i,];eta <- sum(z*b[ix]);se <- sqrt(max(0,as.numeric(t(z)%*%v[ix,ix]%*%z)))
  stopifnot(abs(eta-cv$log_odds_ratio[i])<1e-10,abs(se-cv$standard_error[i])<1e-10,
    abs(exp(eta)/cv$odds_ratio[i]-1)<1e-10,
    abs(exp(eta-qnorm(.975)*se)/cv$ci95_low[i]-1)<1e-10,
    abs(exp(eta+qnorm(.975)*se)/cv$ci95_high[i]-1)<1e-10)
}
fc <- read.csv(file.path(out,"factor_counts.csv"));stopifnot(nrow(fc)==45,sum(fc$n)==s$n,sum(fc$events)==s$events)
cells <- read.csv(file.path(out,"interaction_support_cells.csv"))
for(scope in unique(cells$scope)) {
  ss <- cells[cells$scope==scope,];stopifnot(sum(ss$n)==s$n,sum(ss$events)==s$events)
}
write_json(list(status="passed",checks=c("Full rank and convergence","p-values from LR statistics",
  "BH family of five","Covariance and all nine conditional OR intervals","Model and support cell totals")),
  file.path(out,"local_verification.json"),auto_unbox=TRUE,pretty=TRUE)
cat("PASS: new parallel results independently recomputed from aggregate coefficients, covariance and likelihood statistics\n")
