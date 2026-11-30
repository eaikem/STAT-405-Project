# Shared transformations and Firth regression utilities.
local_library <- Sys.getenv("GRAPH1_R_LIBRARY", "")
if (nzchar(local_library)) .libPaths(c(local_library, .libPaths()))
suppressPackageStartupMessages(library(logistf))
suppressPackageStartupMessages(library(jsonlite))
raw_names <- paste0("smart_", c(5, 9, 194, 197, 198), "_raw")
base_terms <- c("smart5_nonzero", "age_basis", "temperature_5c", "smart197_nonzero", "smart198_nonzero", "hdd_group")

write_json <- function(x, path) write_json_impl(x, path)

write_json_impl <- function(x, path) jsonlite::write_json(x, path, auto_unbox = TRUE, pretty = TRUE, 
    na = "null", digits = 15)

count_rows <- function(d) list(n = nrow(d), events = sum(d$y == 1, na.rm = TRUE), non_events = sum(d$y == 
    0, na.rm = TRUE), unknown_outcome = sum(is.na(d$y)))

capture_warnings <- function(expr) {
    warns <- character()
    value <- withCallingHandlers(expr, warning = function(w) {
        warns <<- c(warns, conditionMessage(w))
        invokeRestart("muffleWarning")
    })
    list(value = value, warnings = unique(warns))
}

read_cohort <- function(path) {
    need <- c("model", "baseline_eligible", "integrity_excluded", "y", "complete_followup", "future_failure_observed", 
        "complete_four_raw", "complete_five_raw", raw_names)
    header <- names(read.csv(path, nrows = 0, check.names = FALSE))
    if (!all(need %in% header)) 
        stop("Missing cohort columns: ", paste(setdiff(need, header), collapse = ", "))
    classes <- ifelse(header %in% need, "character", "NULL")
    d <- read.csv(path, colClasses = classes, check.names = FALSE, na.strings = c("", "NA"))
    flags <- c("baseline_eligible", "integrity_excluded", "complete_followup", "future_failure_observed", 
        "complete_four_raw", "complete_five_raw")
    for (f in flags) {
        x <- suppressWarnings(as.numeric(d[[f]]))
        if (anyNA(x) || any(!x %in% c(0, 1))) 
            stop("Invalid binary flag: ", f)
        d[[f]] <- as.integer(x)
    }
    y <- suppressWarnings(as.numeric(d$y))
    if (any(!is.na(d$y) & is.na(y)) || any(!is.na(y) & !y %in% c(0, 1))) 
        stop("Invalid y")
    d$y <- y
    if (any(!is.na(y) & y == 0 & (d$complete_followup != 1 | d$future_failure_observed != 0))) 
        stop("A y=0 lacks complete no-failure follow-up")
    if (any(!is.na(y) & y == 1 & d$future_failure_observed != 1)) 
        stop("A y=1 lacks observed failure")
    for (f in raw_names) d[[f]] <- suppressWarnings(as.numeric(d[[f]]))
    d
}

valid_predictors <- function(d, cols) {
    x <- as.matrix(d[cols])
    rowSums(!is.finite(x) | x < 0) == 0
}

factor_counts <- function(d) {
    groups <- split(seq_len(nrow(d)), d$hdd_group, drop = TRUE)
    if (!length(groups)) 
        return(data.frame())
    do.call(rbind, lapply(names(groups), function(g) {
        x <- d[groups[[g]], , drop = FALSE]
        data.frame(hdd_group = g, n = nrow(x), events = sum(x$y), non_events = sum(x$y == 0))
    }))
}

rcs_raw <- function(x, knots) {
    stopifnot(length(knots) == 4L, all(is.finite(knots)), all(diff(knots) > 0))
    positive_cube <- function(z) pmax(z, 0)^3
    sapply(1:2, function(j) (positive_cube(x - knots[j]) - positive_cube(x - knots[3]) * (knots[4] - 
        knots[j])/(knots[4] - knots[3]) + positive_cube(x - knots[4]) * (knots[3] - knots[j])/(knots[4] - 
        knots[3]))/(knots[4] - knots[1])^2)
}

design_check <- function(mm, weights = rep(1, nrow(mm))) {
    gram <- crossprod(mm * sqrt(weights))
    scale <- sqrt(diag(gram))
    if (any(scale == 0)) 
        return(list(columns = ncol(mm), rank = NA_integer_, full_rank = FALSE))
    eig <- eigen(gram/outer(scale, scale), symmetric = TRUE, only.values = TRUE)$values
    tolerance <- max(eig) * ncol(mm) * .Machine$double.eps * 100
    list(columns = ncol(mm), rank = sum(eig > tolerance), full_rank = all(eig > tolerance), scaled_gram_min_eigenvalue = min(eig), 
        scaled_gram_condition = max(eig)/min(eig), tolerance = tolerance)
}

make_age_transform <- function(x, knots, weights) {
    raw <- rcs_raw(x, knots)
    linear <- cbind(1, x)
    sw <- sqrt(weights)
    projection <- qr.coef(qr(linear * sw), raw * sw)
    residual <- raw - linear %*% projection
    q <- qr(residual * sw)
    stopifnot(q$rank == 2L, identical(q$pivot, 1:2))
    whitening <- solve(qr.R(q)) * sqrt(sum(weights))
    list(knots_10000hours = knots, projection = projection, whitening = whitening, definition = "x=raw9/10000; basis=cbind(x, (rcs_raw(x,knots)-cbind(1,x)%*%projection)%*%whitening)")
}

age_basis_at <- function(x, transform) {
    nonlinear <- (rcs_raw(x, transform$knots_10000hours) - cbind(1, x) %*% transform$projection) %*% 
        transform$whitening
    ans <- cbind(linear = x, nonlinear)
    colnames(ans) <- c("linear", "nonlinear1", "nonlinear2")
    ans
}

add_interaction_design <- function(d, tr) {
    d$age_basis <- I(sweep(age_basis_at(d$power_on_10000h, tr), 2, age_basis_at(4, tr)[1, ], "-"))
    d$ix_age_temperature <- I(d$age_basis * d$temperature_5c)
    d$ix_age_smart5 <- I(d$age_basis * d$smart5_nonzero)
    d$ix_smart5_smart197 <- d$smart5_nonzero * d$smart197_nonzero
    d
}

test_indices <- function(fit, indices, label, expected_df, control, n, events) {
    stopifnot(length(indices) == expected_df, !anyDuplicated(indices))
    cat("Same-penalty PLR:", label, "(", expected_df, "df )\n")
    w <- capture_warnings(logistftest(fit, test = indices, values = rep(0, length(indices)), control = control))
    stat <- 2 * as.numeric(w$value$loglik["full"] - w$value$loglik["null"])
    df <- as.numeric(w$value$df)
    ok <- !length(w$warnings) && is.finite(stat) && stat >= -1e-07 && df == expected_df
    list(row = data.frame(term = label, n_full = n, n_restricted = n, events = events, df_difference = df, 
        lr_statistic = stat, p_value = if (ok) pchisq(max(0, stat), df, lower.tail = FALSE) else NA_real_, 
        valid = ok), warnings = w$warnings)
}

export_support <- function(d, out) {
    cell <- function(idx, scope, label) {
        z <- d[idx, , drop = FALSE]
        data.frame(scope = scope, cell = label, n = nrow(z), events = sum(z$y), non_events = sum(z$y == 
            0), failure_fraction = if (nrow(z)) 
            mean(z$y)
        else NA_real_, models = length(unique(z$model)))
    }
    rows <- list()
    for (b5 in 0:1) for (b197 in 0:1) rows[[length(rows) + 1L]] <- cell(which(d$smart5_nonzero == b5 & 
        d$smart197_nonzero == b197), "SMART5_by_SMART197", paste0("B5=", b5, ";B197=", b197))
    for (b5 in 0:1) for (b197 in 0:1) for (b198 in 0:1) rows[[length(rows) + 1L]] <- cell(which(d$smart5_nonzero == 
        b5 & d$smart197_nonzero == b197 & d$smart198_nonzero == b198), "three_binary_SMARTs", paste0("B5=", 
        b5, ";B197=", b197, ";B198=", b198))
    aq <- unname(quantile(d$power_on_10000h, seq(0, 1, 0.2), type = 7))
    stopifnot(all(diff(aq) > 0))
    tq <- unique(unname(quantile(d$smart_194_raw, c(0, 1/3, 2/3, 1), type = 7)))
    abin <- cut(d$power_on_10000h, breaks = aq, include.lowest = TRUE)
    tbin <- cut(d$smart_194_raw, breaks = tq, include.lowest = TRUE)
    for (ag in levels(abin)) for (b5 in 0:1) rows[[length(rows) + 1L]] <- cell(which(abin == ag & d$smart5_nonzero == 
        b5), "age_quintile_by_SMART5", paste0(ag, " x10000h;B5=", b5))
    for (ag in levels(abin)) for (tg in levels(tbin)) rows[[length(rows) + 1L]] <- cell(which(abin == 
        ag & tbin == tg), "age_quintile_by_temperature_tertile", paste0(ag, " x10000h;T=", tg, " C"))
    write.csv(do.call(rbind, rows), file.path(out, "interaction_support_cells.csv"), row.names = FALSE)
    by5 <- lapply(0:1, function(v) unname(quantile(d$power_on_10000h[d$smart5_nonzero == v], c(0.01, 
        0.99), type = 7)))
    list(age_quintile_breaks_hours = aq * 10000, temperature_tertile_breaks_c = tq, age_display_range = unname(quantile(d$power_on_10000h, 
        c(0.01, 0.99), type = 7)), age_common_smart5_range = c(max(vapply(by5, `[`, numeric(1), 1)), 
        min(vapply(by5, `[`, numeric(1), 2))), note = "Descriptive support only. Nonempty pooled cells do not establish within-model overlap or independence.")
}

checked_fit <- function(formula, g, initial, control) {
    w <- capture_warnings(logistf(formula, data = g, weights = frequency, pl = FALSE, firth = TRUE, init = initial, 
        control = control, na.action = na.fail, model = TRUE))
    f <- w$value
    ok <- !length(w$warnings) && all(is.finite(coef(f))) && all(is.finite(diag(vcov(f)))) && all(diag(vcov(f)) > 
        0) && all(f$iter < control$maxit) && all(is.finite(f$conv)) && all(abs(f$conv) <= c(control$lconv, 
        control$gconv, control$xconv) * 1.01)
    if (!ok) 
        stop("Fit failed numerical checks: ", paste(w$warnings, collapse = ";"))
    list(fit = f, diagnostics = list(warnings = w$warnings, iterations = as.list(f$iter), convergence = as.list(f$conv)))
}

selected_contrasts <- function(f, out) {
    b <- coef(f)
    v <- vcov(f)
    spec <- data.frame(contrast = c("SMART5_when_SMART197_zero", "SMART5_when_SMART197_positive", "SMART197_when_SMART5_zero", 
        "SMART197_when_SMART5_positive", "interaction_ratio_of_ORs", "both_zero_reference", "SMART5_only_vs_both_zero", 
        "SMART197_only_vs_both_zero", "both_positive_vs_both_zero"), b5 = c(1, 1, 0, 0, 0, 0, 1, 0, 1), 
        b197 = c(0, 0, 1, 1, 0, 0, 0, 1, 1), gamma = c(0, 1, 0, 1, 1, 0, 0, 0, 1))
    rows <- lapply(seq_len(nrow(spec)), function(i) {
        r <- spec[i, ]
        z <- setNames(rep(0, length(b)), names(b))
        z[c("smart5_nonzero", "smart197_nonzero", "ix_smart5_smart197")] <- as.numeric(r[c("b5", "b197", 
            "gamma")])
        eta <- sum(z * b)
        se <- sqrt(max(0, as.numeric(t(z) %*% v %*% z)))
        data.frame(contrast = r$contrast, log_odds_ratio = eta, standard_error = se, odds_ratio = exp(eta), 
            ci95_low = exp(eta - qnorm(0.975) * se), ci95_high = exp(eta + qnorm(0.975) * se), method = "Approximate Wald; hold age, temperature, SMART198 and HDD model fixed")
    })
    write.csv(do.call(rbind, rows), file.path(out, "adjusted_odds_ratios.csv"), row.names = FALSE)
}
