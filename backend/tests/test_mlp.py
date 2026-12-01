import json
import math

from app.ml.mlp import fit_mlp, mlp_predict

XOR = [({"a": 0.0, "b": 0.0}, [0.0]), ({"a": 1.0, "b": 0.0}, [1.0]),
       ({"a": 0.0, "b": 1.0}, [1.0]), ({"a": 1.0, "b": 1.0}, [0.0])]


def _xor_params(seed=3):
    return fit_mlp(XOR, ["a", "b"], hidden=4, outputs=1, head="sigmoid", epochs=2000, seed=seed, rate=0.1)


def test_learns_xor():
    params = _xor_params()
    for x, (target,) in XOR:
        p = mlp_predict(params, x)[0]
        assert (p > 0.5) == (target == 1.0), (x, p)


def test_same_seed_same_weights():
    assert _xor_params(3) == _xor_params(3)
    assert _xor_params(3)["w1"] != _xor_params(4)["w1"]


def test_softmax_outputs_sum_to_one():
    rows = [({"a": 1.0}, [1.0, 0.0, 0.0]), ({"b": 1.0}, [0.0, 1.0, 0.0]), ({"c": 1.0}, [0.0, 0.0, 1.0])]
    params = fit_mlp(rows, ["a", "b", "c"], hidden=6, outputs=3, head="softmax", epochs=300, seed=2)
    for x, target in rows:
        out = mlp_predict(params, x)
        assert math.isclose(sum(out), 1.0, abs_tol=1e-9)
        assert out.index(max(out)) == target.index(1.0)
    # missing inputs count as 0, unknown keys are ignored
    assert mlp_predict(params, {}) == mlp_predict(params, {"zzz": 5.0})
    assert math.isclose(sum(mlp_predict(params, {"zzz": 5.0})), 1.0, abs_tol=1e-9)


def test_params_round_trip_json():
    params = _xor_params()
    again = json.loads(json.dumps(params))
    assert again == params
    assert set(again) == {"inputs", "hidden", "head", "w1", "b1", "w2", "b2"}
    assert mlp_predict(again, {"a": 1.0, "b": 0.0}) == mlp_predict(params, {"a": 1.0, "b": 0.0})
