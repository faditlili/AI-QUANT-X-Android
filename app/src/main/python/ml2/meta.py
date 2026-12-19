"""Meta-labeling model: given a primary signal (side), predict P(trade is profitable after costs).

Engines are comparable through the same interface: "hgb" (scikit-learn, always available), "lightgbm", "xgboost"
(optional, imported lazily). Probabilities are Platt-calibrated on a chronologically LATER slice than the fit slice.
"""
import numpy as np


class EngineUnavailable(ImportError):
    pass


def available_engines():
    out = []
    try:
        from sklearn.ensemble import HistGradientBoostingClassifier  # noqa: F401
        out.append("hgb")
    except ImportError:
        pass
    for name, mod in (("lightgbm", "lightgbm"), ("xgboost", "xgboost")):
        try:
            __import__(mod)
            out.append(name)
        except Exception:
            pass
    return out


def make_engine(name, seed=0):
    if name == "hgb":
        try:
            from sklearn.ensemble import HistGradientBoostingClassifier
        except ImportError as exc:
            raise EngineUnavailable("engine 'hgb' requires scikit-learn: %s" % exc) from exc
        return HistGradientBoostingClassifier(max_depth=3, learning_rate=0.05, max_iter=120, l2_regularization=1.0,
                                              min_samples_leaf=40, random_state=seed)
    try:
        if name == "lightgbm":
            from lightgbm import LGBMClassifier
            return LGBMClassifier(n_estimators=120, learning_rate=0.05, max_depth=3, num_leaves=7, min_child_samples=40,
                                  reg_lambda=1.0, subsample=0.8, subsample_freq=1, colsample_bytree=0.8,
                                  random_state=seed, verbose=-1)
        if name == "xgboost":
            from xgboost import XGBClassifier
            return XGBClassifier(n_estimators=120, learning_rate=0.05, max_depth=3, min_child_weight=5, reg_lambda=1.0,
                                 subsample=0.8, colsample_bytree=0.8, random_state=seed, eval_metric="logloss")
    except ImportError as exc:
        raise EngineUnavailable("engine %r needs its package installed: %s" % (name, exc))
    raise ValueError("unknown engine %r" % (name,))


class Platt:
    """Logistic recalibration; use sklearn when available, otherwise NumPy."""
    def fit(self, p, y):
        z = self._z(p)
        y = np.asarray(y, dtype=float)
        if y.ndim != 1 or len(y) != len(z) or not np.isfinite(y).all():
            raise ValueError("calibration labels must be finite and aligned with probabilities")
        if not np.isin(y, (0.0, 1.0)).all() or len(np.unique(y)) < 2:
            raise ValueError("calibration slice needs both binary classes")
        try:
            from sklearn.linear_model import LogisticRegression
        except ImportError:
            self._coef = self._fit_numpy(z[:, 0], y)
            self._lr = None
        else:
            self._lr = LogisticRegression(C=1.0).fit(z, y.astype(int))
            self._coef = None
        return self

    @staticmethod
    def _z(p):
        p = np.asarray(p, dtype=float)
        if p.ndim != 1 or not np.isfinite(p).all() or np.any((p < 0) | (p > 1)):
            raise ValueError("probabilities must be a finite one-dimensional array within [0, 1]")
        p = np.clip(p, 1e-6, 1 - 1e-6)
        return np.log(p / (1 - p)).reshape(-1, 1)

    @staticmethod
    def _fit_numpy(z, y, max_iter=100, tol=1e-9):
        """Fit 1-D L2 logistic calibration; intercept is unpenalized (C=1)."""
        x = np.column_stack((np.ones(len(z), dtype=float), np.asarray(z, dtype=float)))
        beta = np.array([np.log(y.mean() / (1.0 - y.mean())), 0.0], dtype=float)

        def objective(params):
            linear = x @ params
            return float(np.logaddexp(0.0, linear).sum() - np.dot(y, linear)
                         + 0.5 * params[1] ** 2)

        penalty = np.diag([0.0, 1.0])
        current = objective(beta)
        for _ in range(max_iter):
            linear = x @ beta
            prob = 1.0 / (1.0 + np.exp(-np.clip(linear, -700.0, 700.0)))
            grad = x.T @ (prob - y) + penalty @ beta
            if float(np.max(np.abs(grad))) <= tol:
                return beta
            weights = prob * (1.0 - prob)
            hessian = (x.T * weights) @ x + penalty
            try:
                direction = np.linalg.solve(hessian, grad)
            except np.linalg.LinAlgError as exc:
                raise ValueError("NumPy Platt calibration did not converge") from exc
            step = 1.0
            accepted = False
            for _ in range(40):
                candidate = beta - step * direction
                value = objective(candidate)
                if np.isfinite(value) and value <= current:
                    beta, current = candidate, value
                    accepted = True
                    break
                step *= 0.5
            if not accepted:
                if float(np.max(np.abs(grad))) <= 1e-7:
                    return beta
                raise ValueError("NumPy Platt calibration line search failed")
            if float(np.max(np.abs(step * direction))) <= tol:
                return beta
        linear = x @ beta
        prob = 1.0 / (1.0 + np.exp(-np.clip(linear, -700.0, 700.0)))
        grad = x.T @ (prob - y) + penalty @ beta
        if float(np.max(np.abs(grad))) > 1e-7:
            raise ValueError("NumPy Platt calibration did not converge")
        return beta

    def transform(self, p):
        z = self._z(p)
        if self._lr is not None:
            return self._lr.predict_proba(z)[:, 1]
        linear = self._coef[0] + self._coef[1] * z[:, 0]
        return 1.0 / (1.0 + np.exp(-np.clip(linear, -700.0, 700.0)))


def brier(p, y):
    return float(np.mean((np.asarray(p, dtype=float) - np.asarray(y, dtype=float)) ** 2))
