#!/bin/sh
set -eu
umask 077
mkdir -p "$1" r_libs
export R_LIBS_USER="$PWD/r_libs"
export OPENBLAS_NUM_THREADS=1
export OMP_NUM_THREADS=1
Rscript --vanilla -e '
sys.source(file.path(R.home("etc"), "Rprofile.site"), envir=.GlobalEnv)
options(timeout=300)
install.packages(c("logistf", "jsonlite"), lib=Sys.getenv("R_LIBS_USER"), dependencies=NA, Ncpus=1)
library(logistf)
library(jsonlite)
stopifnot(packageVersion("logistf") == "1.26.1")
sessionInfo()
' > "$1/install_and_versions.txt" 2>&1
tar -czf "$1/r_libs.tar.gz" r_libs
