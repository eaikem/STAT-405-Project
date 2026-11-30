#!/usr/bin/env Rscript
script_arg <- grep("^--file=", commandArgs(), value=TRUE)
project <- dirname(dirname(normalizePath(sub("^--file=", "", script_arg[1]))))
model_script <- file.path(project, "scripts", "run_logistic_model.R")
source(model_script)
set.seed(20261130)
n <- 500L
d <- data.frame(power_on_10000h=runif(n,.2,8),temperature_5c=rnorm(n),
  smart5_nonzero=rbinom(n,1,.3),smart197_nonzero=rbinom(n,1,.25),
  smart198_nonzero=rbinom(n,1,.2),hdd_group=factor(sample(c("A","B","C"),n,TRUE)),frequency=sample(1:3,n,TRUE))
tr <- make_age_transform(d$power_on_10000h,c(.3315,2.0165,4.0916,6.0332),d$frequency)
g <- add_interaction_design(d,tr)
g$y <- rbinom(n,1,plogis(-2+.15*g$power_on_10000h+.2*g$temperature_5c+g$smart5_nonzero+
  1.5*g$smart197_nonzero-.8*g$ix_smart5_smart197))
ctl <- logistf.control(maxit=100,maxhs=0,maxstep=5,lconv=1e-7,gconv=1e-6,xconv=1e-6,collapse=FALSE)
form <- reformulate(c(base_terms,"ix_smart5_smart197"),response="y",env=.GlobalEnv)
f <- checked_fit(form,g,rep(0,ncol(model.matrix(form,g))),ctl)$fit
td <- tempfile("graph1_parallel_test_");dir.create(td)
st <- file.path(td,"fit_state.rds")
saveRDS(list(fit=f,control=ctl,n=sum(g$frequency),events=sum(g$frequency*g$y)),st)
for(term in names(block_df)) {
  od <- file.path(td,term)
  expr <- sprintf('source(%s); test_stage(%s,%s,%s)',
    dQuote(model_script,FALSE),dQuote(term,FALSE),dQuote(od,FALSE),dQuote(st,FALSE))
  status <- system2(file.path(R.home("bin"),"Rscript"),c('--vanilla','-e',shQuote(expr)))
  stopifnot(status==0L)
  got <- read.csv(file.path(od,"result.csv"))
  expected <- test_indices(f,blocks(names(coef(f)))[[term]],term,block_df[[term]],ctl,sum(g$frequency),sum(g$frequency*g$y))$row
  stopifnot(isTRUE(all.equal(got,expected,tolerance=1e-10,check.attributes=FALSE)))
}
stopifnot(length(blocks(names(coef(f)))$smart5_nonzero)==2L,
  length(blocks(names(coef(f)))$smart197_nonzero)==2L)
unlink(td,recursive=TRUE)
cat("PASS: all five serialized cross-process tests match in-process PLR, including interaction hierarchy\n")
