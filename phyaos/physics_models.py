"""Fit compact equations to canonical physical feature values and energies in eV."""

from collections.abc import Mapping
from itertools import combinations
import re
from subprocess import CalledProcessError
from tempfile import TemporaryDirectory

import numpy as np
import sympy


_MAX_TERMS = 8
_MAX_EXPONENT = 8
_BEAM_WIDTH = 4
_RANK_TOLERANCE = 1e-10
_MIN_IMPROVEMENT = 64 * np.finfo(float).eps
_POWERS = (1, 2, -1, -2, 3)


class PySRUnavailable(RuntimeError):
    """The optional symbolic regression runtime could not be initialized."""


def fit_models(train_X, train_y, train_groups, feature_names, feature_units, *,
               max_terms=3, backend="sparse", seed=0) -> list[dict]:
    """Rank an intercept and fitted alternatives by pooled held-out row RMSE.

    Each training supercell group is left out in turn. Sparse feature screening,
    numerical scaling, forward beam search and coefficient fitting are repeated on
    the remaining groups. A sparse candidate's score estimates its term-budget
    procedure, whose selected terms can vary across folds. Its exported equation
    is fitted anew using all training data.

    The sparse library contains single-feature powers and pairwise products and
    ratios. It uses a fixed tie order, independent of ``seed``. PySR uses a
    fixed search budget and a fresh serial search with ``seed`` for each fold
    and the full training fit. Each search drops columns that are constant
    within the data it fits. For PySR, ``max_terms`` sets tree complexity;
    for sparse, it caps the number of nonintercept terms. Zero fits only an
    intercept. Inputs are numeric values in the supplied canonical feature units.
    """
    names = _feature_names(feature_names)
    units = _feature_units(names, feature_units)
    X = _feature_matrix(train_X, names)
    y = _real_array(train_y)
    if y.ndim != 1 or len(y) != len(X) or not len(y) or not np.isfinite(y).all():
        raise ValueError("training energies must be a finite vector with one value per row")
    folds = _group_folds(train_groups, len(y))
    if type(max_terms) is not int or not 0 <= max_terms <= _MAX_TERMS:
        raise ValueError(f"max_terms must be an integer between 0 and {_MAX_TERMS}")
    if backend not in ("sparse", "pysr"):
        raise ValueError("model backend must be 'sparse' or 'pysr'")
    if type(seed) is not int or not 0 <= seed < 2**32:
        raise ValueError("seed must be an integer between 0 and 2**32 - 1")

    baseline = _constant_expression(y)
    baseline_score = _cv_score(X, y, names, folds, [_constant_expression(y[~test]) for test in folds])
    if baseline_score is None:
        raise ValueError("held-out intercept errors exceed finite floating point range")
    models = [_model(baseline, baseline_score, "intercept", len(folds), 0, names, units, X)]
    if max_terms and backend == "sparse":
        library = _term_library(len(names))
        full_path = _sparse_path(X, y, names, library, max_terms)
        if len(full_path) > 1:
            fold_paths = [_sparse_path(X[~test], y[~test], names, library, max_terms) for test in folds]
            for count, expression in enumerate(full_path[1:], 1):
                fold_expressions = [path[min(count, len(path) - 1)] for path in fold_paths]
                score = _cv_score(X, y, names, folds, fold_expressions)
                if score is not None:
                    models.append(_model(expression, score, backend, len(folds), count, names, units, X))
    elif max_terms:
        expression, fold_expressions = _pysr_expressions(X, y, names, folds, max_terms, seed)
        score = _cv_score(X, y, names, folds, fold_expressions)
        if score is not None and _has_feature(expression):
            models.append(_model(expression, score, backend, len(folds), None, names, units, X))
    return sorted(models, key=lambda model: model["cv_rmse_ev"])


def predict_model(model, X, feature_names) -> np.ndarray:
    """Evaluate a serialized expression in canonical feature units and return eV."""
    names = _feature_names(feature_names)
    values = _feature_matrix(X, names)
    if not isinstance(model, Mapping) or "expression" not in model:
        raise ValueError("model must provide a serialized expression")
    return _predict_expression(model["expression"], values, names)


def fit_reference_model(train_X, train_y, train_groups, names, units, features):
    """Fit a predeclared linear feature family without inspecting the final holdout."""
    X = _feature_matrix(train_X, names)
    y = _real_array(train_y)
    folds = _group_folds(train_groups, len(y))
    library = [((names.index(name), 1),) for name in features]

    def fit(matrix, target):
        return _sparse_path(matrix, target, names, library, len(library))[-1]

    expression = fit(X, y)
    fold_expressions = [fit(X[~test], y[~test]) for test in folds]
    validation = _cv_score(X, y, names, folds, fold_expressions)
    if validation is None:
        raise ValueError("reference model fold errors exceed finite floating point range")
    terms = len(expression) - 2 if expression[0] == "+" else 0
    return _model(expression, validation, "reference", len(folds), terms, names, units, X)


def _feature_names(feature_names):
    if isinstance(feature_names, str):
        raise ValueError("feature names must be a sequence of unique nonempty strings")
    names = tuple(feature_names)
    if any(not isinstance(name, str) or not name.strip() for name in names) or len(set(names)) != len(names):
        raise ValueError("feature names must be unique nonempty strings")
    return names


def _feature_units(names, feature_units):
    if isinstance(feature_units, Mapping):
        if set(feature_units) != set(names):
            raise ValueError("provide one canonical unit per feature name")
        units = tuple(feature_units[name] for name in names)
    else:
        if isinstance(feature_units, str):
            raise ValueError("provide one canonical unit per feature name")
        units = tuple(feature_units)
    if len(names) != len(units) or any(not isinstance(unit, str) or not unit.strip() for unit in units):
        raise ValueError("provide one nonempty canonical unit per feature name")
    return dict(zip(names, units))


def _feature_matrix(X, names):
    values = _real_array(X)
    if values.ndim != 2 or values.shape[1] != len(names) or not np.isfinite(values).all():
        raise ValueError("features must be a finite matrix with one column per feature name")
    return values


def _real_array(data):
    try:
        values = np.asarray(data)
        if not np.iscomplexobj(values):
            return values.astype(float, copy=False)
    except (TypeError, ValueError, OverflowError) as error:
        raise ValueError("provide real numeric data") from error
    raise ValueError("provide real numeric data")


def _group_folds(groups, row_count):
    groups = tuple(groups)
    if len(groups) != row_count:
        raise ValueError("provide one supercell group per training row")
    ids = {}
    indices = []
    for group in groups:
        if (group is None or isinstance(group, str) and not group.strip()
                or isinstance(group, (float, np.floating)) and not np.isfinite(group)):
            raise ValueError("training supercell group identifiers must be nonempty and finite")
        try:
            indices.append(ids.setdefault(group, len(ids)))
        except TypeError as error:
            raise ValueError("training supercell group identifiers must be hashable") from error
    if len(ids) < 2:
        raise ValueError("at least two training supercell groups are required for cross-validation")
    indices = np.asarray(indices)
    return [indices == index for index in range(len(ids))]


def _constant_expression(y):
    peak = np.max(np.abs(y))
    return ["number", float(np.mean(y / peak) * peak) if peak > 0 else 0.0]


def _rmse(residual):
    peak = np.max(np.abs(residual))
    if not np.isfinite(peak) or peak == 0:
        return float(peak)
    return float(peak * np.sqrt(np.mean((residual / peak)**2)))


def _cv_score(X, y, names, folds, fold_expressions):
    residual = np.empty_like(y)
    try:
        with np.errstate(over="ignore", invalid="ignore"):
            for test, expression in zip(folds, fold_expressions):
                residual[test] = _predict_expression(expression, X[test], names) - y[test]
    except ValueError:
        return None
    score = _rmse(residual)
    if not np.isfinite(score):
        return None
    scores = [_rmse(residual[test]) for test in folds]
    # Overlapping fits give descriptive ranges rather than confidence intervals.
    return score, scores


def _term_library(feature_count):
    terms = [((feature, exponent),) for exponent in _POWERS for feature in range(feature_count)]
    for left, right in combinations(range(feature_count), 2):
        terms.extend([((left, 1), (right, 1)), ((left, 1), (right, -1)), ((left, -1), (right, 1))])
    return terms


def _design_columns(X, library):
    powers = {}
    columns = []
    for term in library:
        with np.errstate(divide="ignore", invalid="ignore", over="ignore", under="ignore"):
            for feature, exponent in term:
                key = (feature, exponent)
                if key not in powers:
                    powers[key] = np.power(X[:, feature], exponent) if exponent != 1 else X[:, feature]
            column = powers[term[0]] if len(term) == 1 else powers[term[0]] * powers[term[1]]
        if not np.isfinite(column).all():
            continue
        peak = np.max(np.abs(column))
        if peak == 0:
            continue
        scaled = column / peak
        center = np.median(scaled)
        centered = scaled - center
        width = np.max(np.abs(centered))
        if width > _RANK_TOLERANCE:
            columns.append((term, centered / width, peak, center, width))
    return columns


def _sparse_path(X, y, names, library, max_terms):
    base = _constant_expression(y)
    path = [base]
    peak = np.max(np.abs(y))
    if peak == 0 or len(y) < 2:
        return path
    scaled_y = y / peak
    loss = _rmse(scaled_y - np.mean(scaled_y))
    if loss <= _MIN_IMPROVEMENT:
        return path

    columns = _design_columns(X, library)
    intercept = np.ones(len(X))
    beam = [()]
    for _ in range(min(max_terms, len(X) - 1)):
        combinations_at_depth = {
            tuple(sorted((*chosen, index)))
            for chosen in beam
            for index in range(len(columns))
            if index not in chosen
        }
        improvements = []
        for selection in combinations_at_depth:
            trial = np.column_stack((intercept, *(columns[index][1] for index in selection)))
            coefficients, _, rank, _ = np.linalg.lstsq(trial, scaled_y, rcond=_RANK_TOLERANCE)
            if rank < trial.shape[1]:
                continue
            trial_loss = _rmse(trial @ coefficients - scaled_y)
            if trial_loss < loss - _MIN_IMPROVEMENT:
                improvements.append((trial_loss, selection, coefficients))
        beam = []
        for trial_loss, selection, coefficients in sorted(improvements, key=_sparse_rank):
            expression = _sparse_expression(coefficients, [columns[i] for i in selection], peak, names)
            if expression is None:
                continue
            try:
                _predict_expression(expression, X, names)
            except ValueError:
                continue
            if not beam:
                path.append(expression)
                loss = trial_loss
            beam.append(selection)
            if len(beam) == _BEAM_WIDTH:
                break
        if not beam:
            break
    return path


def _sparse_rank(candidate):
    loss, selection, _ = candidate
    return round(loss / _MIN_IMPROVEMENT), selection


def _sparse_expression(coefficients, columns, target_peak, names):
    intercept = coefficients[0]
    addends = []
    with np.errstate(over="ignore", invalid="ignore", under="ignore"):
        for coefficient, (term, _, peak, center, width) in zip(coefficients[1:], columns):
            slope = coefficient / width
            intercept -= slope * center
            # Divide first for large terms and multiply first for small terms to avoid avoidable overflow.
            canonical = (slope / peak) * target_peak if peak >= 1 else (slope * target_peak) / peak
            if not np.isfinite(canonical) or (canonical == 0 and slope != 0):
                return None
            addends.append(["*", ["number", float(canonical)], _term_expression(term, names)])
        intercept *= target_peak
    if not np.isfinite(intercept):
        return None
    return ["+", ["number", float(intercept)], *addends]


def _term_expression(term, names):
    factors = []
    for index, exponent in term:
        feature = ["feature", names[index]]
        factors.append(feature if exponent == 1 else ["pow", feature, exponent])
    return factors[0] if len(factors) == 1 else ["*", *factors]


def _predict_expression(expression, X, names):
    features = {name: X[:, index] for index, name in enumerate(names)}
    remaining = 2048

    def finite(result):
        if not np.isfinite(result).all():
            raise ValueError("expression produced a non-finite intermediate value")
        return result

    def evaluate(node, depth=0):
        nonlocal remaining
        remaining -= 1
        if depth > 32 or remaining < 0:
            raise ValueError("invalid expression: exceeds size or depth limit")
        if not isinstance(node, list) or not node or not isinstance(node[0], str):
            raise ValueError("invalid expression node")
        kind, *args = node
        if kind == "feature" and len(args) == 1 and isinstance(args[0], str):
            if args[0] not in features:
                raise ValueError(f"unknown feature {args[0]!r} in expression")
            return features[args[0]]
        if kind == "number" and len(args) == 1:
            try:
                if type(args[0]) in (int, float) and np.isfinite(float(args[0])):
                    return np.float64(args[0])
            except OverflowError:
                pass
            raise ValueError("expression constant must be a finite number")
        if kind == "pow" and len(args) == 2:
            exponent = args[1]
            if type(exponent) is not int or abs(exponent) > _MAX_EXPONENT:
                raise ValueError(f"expected an integer exponent between {-_MAX_EXPONENT} and {_MAX_EXPONENT}")
            return finite(np.power(evaluate(args[0], depth + 1), exponent))
        if kind in ("+", "*") and len(args) >= 2:
            combine = np.add if kind == "+" else np.multiply
            result = evaluate(args[0], depth + 1)
            for child in args[1:]:
                result = finite(combine(result, evaluate(child, depth + 1)))
            return result
        raise ValueError(f"invalid expression node {kind!r}")

    with np.errstate(divide="ignore", invalid="ignore", over="ignore", under="ignore"):
        result = evaluate(expression)
    return np.broadcast_to(result, (len(X),)).copy()


def _model(expression, validation, backend, fold_count, term_count, names, units, X):
    symbols = {name: sympy.Symbol(f"q{index}") for index, name in enumerate(names)}
    expected = _predict_expression(expression, X, names)
    formula = _to_sympy(expression, symbols)
    evaluate = sympy.lambdify(tuple(symbols.values()), formula, modules="numpy")
    with np.errstate(divide="ignore", over="ignore", invalid="ignore", under="ignore"):
        actual = evaluate(*X.T)
        if not np.allclose(actual, expected, atol=1e-12, rtol=1e-10):
            raise ValueError("exported equation does not reproduce its serialized predictions")
    labels = {str(symbol): name if name.isidentifier() else repr(name) for name, symbol in symbols.items()}
    display = re.sub(r"\bq[0-9]+\b", lambda match: labels[match[0]], sympy.sstr(formula))
    score, fold_scores = validation
    return {
        "backend": backend,
        "equation": f"E / eV = {display}",
        "expression": expression,
        "cv_rmse_ev": score,
        "cv_fold_rmse_ev": fold_scores,
        "cv_fold_rmse_range_ev": [min(fold_scores), max(fold_scores)],
        "cv_scope": "leave_one_training_supercell_group_out",
        "cv_algorithm": {"intercept": "fold_mean", "sparse": "foldwise_sparse_beam_search",
                         "pysr": "foldwise_pysr_search",
                         "reference": "foldwise_linear_subset_from_declared_features"}[backend],
        "cv_fold_count": fold_count,
        "term_count": term_count,
        "target_unit": "eV",
        "feature_units": dict(units),
        "feature_reference_values": dict.fromkeys(names, 1.0),
    }


def _to_sympy(expression, symbols):
    kind, *args = expression
    if kind == "feature":
        return symbols[args[0]]
    if kind == "number":
        return sympy.Float(args[0], 17)
    if kind == "pow":
        return sympy.Pow(_to_sympy(args[0], symbols), args[1], evaluate=False)
    combine = sympy.Add if kind == "+" else sympy.Mul
    return combine(*(_to_sympy(child, symbols) for child in args), evaluate=False)


def _from_sympy(expression, names):
    if isinstance(expression, sympy.Symbol):
        if str(expression) not in names:
            raise ValueError("PySR returned an unknown feature")
        return ["feature", names[str(expression)]]
    if isinstance(expression, (sympy.Float, sympy.Rational)) and expression.is_finite:
        return ["number", float(expression)]
    if isinstance(expression, sympy.Pow):
        base, exponent = expression.args
        if not isinstance(exponent, sympy.Integer) or abs(exponent) > _MAX_EXPONENT:
            raise ValueError("PySR returned an unsupported exponent")
        return ["pow", _from_sympy(base, names), int(exponent)]
    if isinstance(expression, (sympy.Add, sympy.Mul)):
        kind = "+" if isinstance(expression, sympy.Add) else "*"
        return [kind, *(_from_sympy(arg, names) for arg in expression.args)]
    raise ValueError("PySR returned an unsupported expression")


def _has_feature(expression):
    kind, *args = expression
    if kind == "feature":
        return True
    if kind == "number":
        return False
    if kind == "pow":
        return _has_feature(args[0])
    return any(_has_feature(child) for child in args)


def _pysr_expressions(X, y, names, folds, max_terms, seed):
    """Use the PySR 1.5.9 estimator API with an arithmetic-only search."""
    try:
        from pysr import PySRRegressor
    except (ImportError, OSError, RuntimeError, CalledProcessError) as error:
        raise PySRUnavailable("PySR backend unavailable. Install PySR and initialize its Julia runtime.") from error

    symbols = {f"q{index}": name for index, name in enumerate(names)}
    if not symbols:
        return _constant_expression(y), [_constant_expression(y[~test]) for test in folds]

    def fit(features, target):
        peak = np.max(np.abs(features), axis=0)
        scaled = features / np.where(peak > 0, peak, 1)
        active = np.ptp(scaled, axis=0) > _RANK_TOLERANCE
        if not active.any():
            return _constant_expression(target)
        active_symbols = {
            symbol: name for (symbol, name), varies in zip(symbols.items(), active, strict=True) if varies
        }
        with TemporaryDirectory(prefix="phyaos-pysr-") as output_directory:
            search = PySRRegressor(
                binary_operators=["+", "-", "*", "/"],
                unary_operators=[],
                model_selection="best",
                maxsize=min(5 + 4 * max_terms, 25),
                maxdepth=min(4 + max_terms, 8),
                max_evals=10_000,
                niterations=24,
                populations=4,
                population_size=24,
                ncycles_per_iteration=48,
                precision=64,
                random_state=seed,
                parallelism="serial",
                deterministic=True,
                progress=False,
                verbosity=0,
                input_stream="devnull",
                output_directory=output_directory,
            )
            search.fit(features[:, active], target, variable_names=list(active_symbols))
            expression = _from_sympy(search.sympy(), active_symbols)
            _predict_expression(expression, features, names)
            return expression

    return fit(X, y), [fit(X[~test], y[~test]) for test in folds]
