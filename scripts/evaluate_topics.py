#!/usr/bin/env python3
"""Measure complaint-topic taggers against labelled passages, and train the saved one.

Compares the seed-prototype scorer (no training) with per-topic logistic
regression on the stored passage embeddings. Passages are split by review into
a training part (thresholds and weights are fitted there) and a held-out test
part (the reported numbers). With --save, the linear tagger is refitted on all
labels with the cross-validated thresholds and written to
backend/intelligence/topic_model.json, together with the held-out metrics.

    python scripts/evaluate_topics.py --labels data/eval/topic_labels_silver.jsonl [--save]

With --sentence-labels (from ``label_topics.py --sentences``), the sentence tagger
is trained instead: topic heads and a complaint gate on sentence embeddings,
topic thresholds chosen on passage-level scores (max over a passage's sentences)
with folds grouped by review; sentences the gate scores below --gate-threshold
are not tagged. Thresholds are count-calibrated by default (as many tagged
passages as labelled ones, so topic rates are not inflated); --f1-thresholds
maximises F1 instead. It is compared with the passage tagger on the same
held-out passages, and, when the mock workspace is loaded, on the mock
connector's planted ground truth (praise sentences must not be tagged).

    python scripts/evaluate_topics.py --sentence-labels data/eval/topic_sentence_labels.jsonl [--save]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sqlalchemy import select, tuple_  # noqa: E402

from backend.database.models import ReviewChunk  # noqa: E402
from backend.database.session import session_scope  # noqa: E402
from backend.intelligence.aspects import TOPICS  # noqa: E402
from backend.intelligence.topic_tagger import LinearScorer, PrototypeScorer, TopicTagger  # noqa: E402

KEYS = [t.key for t in TOPICS]
MIN_POSITIVES = 8  # topics with fewer labelled positives in training are never tagged


def load(labels_path: Path, workspace_id: str):
    rows = [json.loads(line) for line in labels_path.open()]
    with session_scope() as s:
        emb = {
            (r, c): np.asarray(e, dtype=np.float32)
            for r, c, e in s.execute(
                select(ReviewChunk.review_id, ReviewChunk.chunk_index, ReviewChunk.embedding).where(
                    ReviewChunk.workspace_id == workspace_id,
                    tuple_(ReviewChunk.review_id, ReviewChunk.chunk_index).in_(
                        [(r["review_id"], r["chunk_index"]) for r in rows]
                    ),
                )
            )
        }
    rows = [r for r in rows if (r["review_id"], r["chunk_index"]) in emb]
    X = np.stack([emb[(r["review_id"], r["chunk_index"])] for r in rows])
    Y = np.array([[k in r["topics"] for k in KEYS] for r in rows], dtype=bool)
    test = np.array([int(hashlib.md5(r["review_id"].encode()).hexdigest(), 16) % 5 < 2 for r in rows])
    return rows, X, Y, test


def best_threshold(scores: np.ndarray, y: np.ndarray) -> float:
    """Threshold maximising F1 on (scores, y); +inf when there is nothing to find."""
    if y.sum() == 0:
        return float("inf")
    best, best_f1 = float("inf"), -1.0
    for t in np.unique(np.quantile(scores, np.linspace(0.5, 0.999, 400))):
        p = scores >= t
        tp = (p & y).sum()
        f1 = 2 * tp / (p.sum() + y.sum()) if tp else 0.0
        if f1 > best_f1:
            best, best_f1 = float(t), f1
    return best


def count_matching_threshold(scores: np.ndarray, y: np.ndarray) -> float:
    """Threshold at which the number of predicted positives equals the number of labelled ones, so topic
    rates are unbiased in count; +inf when there is nothing to find."""
    k = int(y.sum())
    if k == 0:
        return float("inf")
    return float(np.sort(scores)[::-1][k - 1])


def prf(pred: np.ndarray, y: np.ndarray) -> dict:
    tp, fp, fn = int((pred & y).sum()), int((pred & ~y).sum()), int((~pred & y).sum())
    p = tp / (tp + fp) if tp + fp else 0.0
    r = tp / (tp + fn) if tp + fn else 0.0
    return {"precision": round(p, 3), "recall": round(r, 3), "f1": round(2 * p * r / (p + r), 3) if p + r else 0.0, "support": tp + fn}


def report(name: str, P: np.ndarray, Y: np.ndarray) -> dict:
    per = {k: prf(P[:, j], Y[:, j]) for j, k in enumerate(KEYS)}
    micro = prf(P.ravel(), Y.ravel())
    eligible = [v for v in per.values() if v["support"] >= 5]
    macro = round(float(np.mean([v["f1"] for v in eligible])), 3) if eligible else 0.0
    any_pred, any_true = P.any(axis=1), Y.any(axis=1)
    print(f"\n{name}: micro P {micro['precision']} R {micro['recall']} F1 {micro['f1']} · macro F1 {macro} (topics with ≥5 test labels)")
    print(f"  'has any complaint topic': {prf(any_pred, any_true)}")
    for k, v in per.items():
        print(f"  {k:18s} P {v['precision']:.2f} R {v['recall']:.2f} F1 {v['f1']:.2f}  n={v['support']}")
    return {"micro": micro, "macro_f1": macro, "per_topic": per}


def fit_linear(X: np.ndarray, Y: np.ndarray, C: float) -> tuple[LinearScorer, np.ndarray]:
    """Logistic regression per topic; thresholds from 5-fold out-of-fold scores."""
    from sklearn.linear_model import LogisticRegression
    from sklearn.model_selection import StratifiedKFold, cross_val_predict

    Xu = X / np.linalg.norm(X, axis=1, keepdims=True)
    W = np.zeros((len(KEYS), X.shape[1]), dtype=np.float32)
    b = np.full(len(KEYS), -20.0, dtype=np.float32)
    thr = np.full(len(KEYS), np.inf, dtype=np.float32)
    for j in range(len(KEYS)):
        y = Y[:, j]
        if y.sum() < MIN_POSITIVES:
            continue
        clf = LogisticRegression(C=C, class_weight="balanced", max_iter=2000)
        folds = StratifiedKFold(n_splits=min(5, int(y.sum())), shuffle=True, random_state=0)
        oof = cross_val_predict(clf, Xu, y, cv=folds, method="predict_proba")[:, 1]
        thr[j] = best_threshold(oof, y)
        clf.fit(Xu, y)
        W[j], b[j] = clf.coef_[0], clf.intercept_[0]
    return LinearScorer(W, b), thr


# ------------------------------------------------------------------ sentence tagger


def _group_folds(groups: np.ndarray, k: int = 5) -> np.ndarray:
    # Salted: the train/test split hashes the same review ids, so unsalted folds would be empty.
    return np.array([int(hashlib.md5(f"fold|{g}".encode()).hexdigest(), 16) % k for g in groups])


def fit_sentence(XS, YS, owner, groups, Yp, C: float, gate_threshold: float | None, calibrate: bool = False):
    """Topic heads on sentences with per-topic thresholds on out-of-fold passage max-scores, plus (when
    ``gate_threshold`` is set) a complaint gate. Thresholds are fitted without the gate, which only removes
    sentences it is confident are not complaints."""
    from sklearn.linear_model import LogisticRegression

    n_pass = Yp.shape[0]
    fold = _group_folds(groups[owner])
    anyc = YS.any(axis=1)

    def fit_all(idx):
        W = np.zeros((len(KEYS), XS.shape[1]), dtype=np.float32)
        b = np.full(len(KEYS), -20.0, dtype=np.float32)
        for j in range(len(KEYS)):
            if YS[idx, j].sum() >= MIN_POSITIVES:
                clf = LogisticRegression(C=C, class_weight="balanced", max_iter=3000).fit(XS[idx], YS[idx, j])
                W[j], b[j] = clf.coef_[0], clf.intercept_[0]
        return TopicTagger(LinearScorer(W, b), np.zeros(len(KEYS)), "tmp", unit="sentence")

    oof = np.zeros((len(XS), len(KEYS)), dtype=np.float32)
    for f in range(5):
        oof[fold == f] = fit_all(np.flatnonzero(fold != f)).scores(XS[fold == f])
    gate = gate_oof = None
    if gate_threshold is not None:
        # The gate removes sentences before thresholds are chosen, so thresholds see what tagging will see.
        gate_oof = np.zeros(len(XS), dtype=np.float32)
        for f in range(5):
            g = LogisticRegression(C=C, class_weight="balanced", max_iter=3000).fit(XS[fold != f], anyc[fold != f])
            gate_oof[fold == f] = g.predict_proba(XS[fold == f])[:, 1]
        oof = np.where(gate_oof[:, None] >= gate_threshold, oof, 0.0)
        g = LogisticRegression(C=C, class_weight="balanced", max_iter=3000).fit(XS, anyc)
        gate = LinearScorer(g.coef_, g.intercept_)
    pooled = np.zeros((n_pass, len(KEYS)), dtype=np.float32)
    np.maximum.at(pooled, owner, oof)
    pick = count_matching_threshold if calibrate else best_threshold
    thr = np.array([
        pick(pooled[:, j], Yp[:, j]) if YS[:, j].sum() >= MIN_POSITIVES else np.inf for j in range(len(KEYS))
    ], dtype=np.float32)
    tagger = fit_all(np.arange(len(XS)))
    tagger.thresholds = thr
    if gate is not None:
        tagger.gate, tagger.gate_threshold = gate, gate_threshold
    return tagger


def mock_check(tagger: TopicTagger, embedder, workspace: str = "mock") -> dict | None:
    """Planted ground truth from the mock connector: per-topic precision/recall over reviews, and how
    often a praise-only review gets any complaint topic."""
    from sqlalchemy import text as sql

    with session_scope() as s:
        rows = s.execute(sql(
            "select c.text, c.embedding::text, r.source_payload->'planted_topics' from review_chunks c "
            "join reviews r using (workspace_id, review_id) where c.workspace_id = :ws and c.chunk_index = 0"
        ), {"ws": workspace}).all()
    if not rows:
        return None
    X = np.stack([np.asarray(json.loads(e), dtype=np.float32) for _, e, _ in rows])
    P = tagger.passage_scores([t for t, _, _ in rows], X, embedder) >= tagger.thresholds
    planted = ["charging", "connectivity", "battery", "comfort_fit", "sound_quality"]
    Y = np.array([[k in (p or []) for k in KEYS] for _, _, p in rows])
    praise_only = ~Y.any(axis=1)
    other = [j for j, k in enumerate(KEYS) if k not in planted]
    return {
        "reviews": len(rows),
        "praise_only_reviews_tagged": round(float(P[praise_only].any(axis=1).mean()), 3),
        "unplanted_topics_per_100_reviews": round(float(P[:, other].sum() / len(rows) * 100), 1),
        "planted_topics": {k: prf(P[:, KEYS.index(k)], Y[:, KEYS.index(k)]) for k in planted},
    }


def print_mock(name: str, m: dict | None) -> None:
    if m is None:
        print(f"\n{name}: mock workspace not loaded, skipped")
        return
    print(f"\n{name} on mock ground truth ({m['reviews']} reviews): praise-only reviews tagged "
          f"{m['praise_only_reviews_tagged']:.1%}, unplanted topics per 100 reviews {m['unplanted_topics_per_100_reviews']}")
    for k, v in m["planted_topics"].items():
        print(f"  {k:18s} P {v['precision']:.2f} R {v['recall']:.2f}  n={v['support']}")


def main_sentences(args) -> None:
    from backend.intelligence.embeddings import get_embedder
    rows = [json.loads(line) for line in (ROOT / args.sentence_labels).open()]
    _, Xp_all, _, _ = load(ROOT / args.sentence_labels, args.workspace)  # stored passage embeddings, same order
    assert len(Xp_all) == len(rows), f"{len(rows) - len(Xp_all)} labelled passages missing from workspace {args.workspace}"
    embedder = get_embedder()
    owner = np.array([i for i, r in enumerate(rows) for _ in r["sentences"]])
    XS = np.asarray(embedder.embed([t for r in rows for t in r["sentences"]]), dtype=np.float32)
    YS = np.array([[k in ts for k in KEYS] for r in rows for ts in r["sentence_topics"]], dtype=bool)
    Yp = np.array([[any(k in ts for ts in r["sentence_topics"]) for k in KEYS] for r in rows], dtype=bool)
    Yp_old = np.array([[k in r["topics"] for k in KEYS] for r in rows], dtype=bool)
    groups = np.array([r["review_id"] for r in rows])
    test = np.array([int(hashlib.md5(g.encode()).hexdigest(), 16) % 5 < 2 for g in groups])
    stest = test[owner]
    texts = [r["text"] for r in rows]
    print(f"{len(rows)} passages / {len(XS)} sentences ({(~test).sum()} train / {test.sum()} test passages, split by review); "
          f"{YS.any(axis=1).mean():.1%} of sentences report a problem")

    # Passage tagger retrained on the train split only (the saved one has seen the test passages).
    lin, lthr = fit_linear(Xp_all[~test], Yp_old[~test], args.C)
    passage = TopicTagger(lin, lthr, "passage-train-split")
    results = {"passage (current approach)": passage}
    tr_owner_map = -np.ones(len(rows), dtype=int)
    tr_owner_map[~test] = np.arange((~test).sum())
    for g in (None, args.gate_threshold):
        t = fit_sentence(XS[~stest], YS[~stest], tr_owner_map[owner[~stest]], groups[~test], Yp[~test], args.C, g,
                         calibrate=args.calibrate)
        results["sentence" if g is None else "sentence + complaint gate"] = t
    summary = {}
    for name, t in results.items():
        P = t.passage_scores([texts[i] for i in np.flatnonzero(test)], Xp_all[test], embedder) >= t.thresholds
        summary[name] = report(f"{name.upper()} vs sentence-derived passage labels", P, Yp[test])
        print_mock(name, mock_check(t, embedder))

    if args.save:
        choice = "sentence + complaint gate" if args.gate else "sentence"
        final = fit_sentence(XS, YS, owner, groups, Yp, args.C, args.gate_threshold if args.gate else None,
                             calibrate=args.calibrate)
        final.version = (f"sentence{f'-gate{args.gate_threshold}' if args.gate else ''}"
                         f"{'-cal' if args.calibrate else ''}-C{args.C}-n{len(XS)}")
        metrics = {
            "labels": "silver: Claude-labelled sentences (scripts/label_topics.py --sentences)",
            "passages": len(rows),
            "sentences": int(len(XS)),
            "held_out_test_passages": int(test.sum()),
            **summary[choice],
            "mock_ground_truth": mock_check(results[choice], embedder),
        }
        final.save(metrics=metrics)
        print(f"\nsaved {final.version}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--labels", default="data/eval/topic_labels_silver.jsonl")
    ap.add_argument("--workspace", default="demo")
    ap.add_argument("--C", type=float, default=2.0)
    ap.add_argument("--save", action="store_true")
    ap.add_argument("--sentence-labels", help="train/evaluate the sentence tagger on these labels")
    ap.add_argument("--no-gate", dest="gate", action="store_false", help="save the sentence tagger without the gate")
    ap.add_argument("--f1-thresholds", dest="calibrate", action="store_false",
                    help="sentence tagger: per-topic thresholds maximising F1 instead of matching labelled counts")
    ap.add_argument("--gate-threshold", type=float, default=0.5,
                    help="complaint-gate probability below which a sentence is not tagged")
    args = ap.parse_args()
    if args.sentence_labels:
        return main_sentences(args)

    rows, X, Y, test = load(ROOT / args.labels, args.workspace)
    tr = ~test
    print(f"{len(rows)} labelled passages ({tr.sum()} train / {test.sum()} test, split by review); "
          f"{Y.any(axis=1).mean():.1%} have at least one complaint topic")

    from backend.intelligence.embeddings import get_embedder

    proto = PrototypeScorer(get_embedder())
    S_tr, S_te = proto.scores(X[tr]), proto.scores(X[test])
    thr = np.array([best_threshold(S_tr[:, j], Y[tr, j]) for j in range(len(KEYS))])
    report("PROTOTYPE (seed similarity)", S_te >= thr, Y[test])

    lin, lthr = fit_linear(X[tr], Y[tr], args.C)
    linear_metrics = report("LINEAR (logistic regression on embeddings)", lin.scores(X[test]) >= lthr, Y[test])

    if args.save:
        final, fthr = fit_linear(X, Y, args.C)
        tagger = TopicTagger(final, fthr, version=f"linear-C{args.C}-n{len(rows)}")
        metrics = {
            "labels": "silver: Claude-labelled passages (scripts/label_topics.py)",
            "passages": len(rows),
            "held_out_test_passages": int(test.sum()),
            **linear_metrics,
        }
        tagger.save(metrics=metrics)
        print(f"\nsaved {tagger.version}; topics never tagged (too few labels): "
              f"{[k for k, t in zip(KEYS, fthr) if not np.isfinite(t)]}")


if __name__ == "__main__":
    main()
