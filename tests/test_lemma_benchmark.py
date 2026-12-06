import json
import json
import os
from pathlib import Path

import pytest

from lemma_benchmark import (
    LEAN_PROJECT,
    TARGET_NAME,
    assemble_check_file,
    build_prompt,
    discover_generations,
    extract_lean_code,
    load_dataset,
    load_formal_statement,
    main,
    split_imports,
    verify_generations,
    verify_lean_submission,
)


DATASET = Path("datasets/lemma_proving/ceremade_lemmas.json")
LEAN_TASK = "koubbi-2026-lemma-6"
REFERENCE_PROOF = Path(f"datasets/lemma_proving/generations/claude-opus-5-5/{LEAN_TASK}.lean")

requires_dataset = pytest.mark.skipif(
    not DATASET.is_file(),
    reason="the lemma dataset is kept local (unpublished sources) and is not in the repository",
)

requires_lean = pytest.mark.skipif(
    os.environ.get("LEAN_TESTS") != "1"
    or not (LEAN_PROJECT / ".lake" / "packages" / "mathlib").exists(),
    reason="set LEAN_TESTS=1 with Mathlib built in lean/ to run Lean checks (~20s each)",
)


@requires_dataset
def test_dataset_loads_and_prompt_excludes_source_metadata() -> None:
    records = load_dataset(DATASET)
    assert len(records) == len(json.loads(DATASET.read_text(encoding="utf-8")))

    prompt = build_prompt(records[0])
    assert "Statement to prove:" in prompt
    assert "proof_pages" not in prompt
    assert "Papers/Chambolle" not in prompt
    assert "K(t,u)" in prompt


@requires_dataset
def test_dataset_rejects_duplicate_ids(tmp_path: Path) -> None:
    record = load_dataset(DATASET)[0]
    dataset = tmp_path / "duplicate.json"
    dataset.write_text(json.dumps([{**record, "id": "same"}] * 2), encoding="utf-8")

    with pytest.raises(ValueError, match="duplicate task id"):
        load_dataset(dataset)


@requires_dataset
def test_cli_validates_dataset_and_formal_statements(capsys) -> None:
    assert main(["validate", "--dataset", str(DATASET)]) == 0
    count = len(json.loads(DATASET.read_text(encoding="utf-8")))
    assert f"Valid dataset: {count} task(s)" in capsys.readouterr().out


@requires_dataset
def test_formal_statement_is_parsed_and_renamed() -> None:
    formal = load_formal_statement(LEAN_TASK)
    assert formal.theorem_name == "koubbi_2026_lemma_6_bd_sub_b"
    assert formal.imports == ["import Mathlib"]
    assert f"theorem {TARGET_NAME}" in formal.body
    assert formal.theorem_name not in formal.body


def test_formal_statement_requires_a_single_sorry_theorem(tmp_path: Path) -> None:
    (tmp_path / "x.lean").write_text("import Mathlib\ntheorem a : True := trivial\n")
    with pytest.raises(ValueError, match="must end with 'sorry'"):
        load_formal_statement("x", tmp_path)


@requires_dataset
def test_lean_prompt_contains_formal_statement() -> None:
    record = next(r for r in load_dataset(DATASET) if r["id"] == LEAN_TASK)
    prompt = build_prompt(record, load_formal_statement(LEAN_TASK))
    assert "theorem koubbi_2026_lemma_6_bd_sub_b" in prompt
    assert "Statement to prove:" in prompt
    assert "Papers/Koubbi" not in prompt


@requires_dataset
def test_split_imports_and_check_file_layout() -> None:
    imports, body = split_imports("-- header\nimport Mathlib\n\nimport Aesop\ntheorem t : True := trivial")
    assert imports == ["import Mathlib", "import Aesop"]
    assert body.startswith("theorem t")

    formal = load_formal_statement(LEAN_TASK)
    source, body_start, check_start = assemble_check_file(formal, "import Mathlib\nimport Aesop\ndef mark := 0")
    lines = source.splitlines()
    assert lines[0] == "import Mathlib" and lines[1] == "import Aesop"
    # The benchmark statement is elaborated before any submission code.
    assert source.index(TARGET_NAME) < source.index("def mark")
    assert lines[body_start - 1] == "def mark := 0"
    assert lines[check_start - 1].startswith("example : type_of%")


def test_extract_lean_code_takes_last_fenced_block() -> None:
    reply = "Sketch:\n```lean\nfirst\n```\nFinal:\n```lean4\nsecond\n```\n"
    assert extract_lean_code(reply) == "second\n"
    assert extract_lean_code("theorem t : True := trivial") == "theorem t : True := trivial"


def test_discover_and_skip_natural_language(tmp_path: Path) -> None:
    (tmp_path / "model-a").mkdir()
    (tmp_path / "model-a" / "chambolle-2012-lemma-1.md").write_text("Proof. ...")
    (tmp_path / "model-a" / "notes.json").write_text("{}")
    found = discover_generations(tmp_path)
    assert [(m, t) for m, t, _ in found] == [("model-a", "chambolle-2012-lemma-1")]
    [result] = verify_generations(found)
    assert result.status == "not_machine_checkable"


def test_lean_generation_without_formal_statement(tmp_path: Path) -> None:
    (tmp_path / "m").mkdir()
    (tmp_path / "m" / "chambolle-2012-lemma-1.lean").write_text("theorem t : True := trivial")
    [result] = verify_generations(discover_generations(tmp_path))
    assert result.status == "no_formal_statement"


@requires_lean
@requires_dataset
def test_reference_proof_verifies() -> None:
    formal = load_formal_statement(LEAN_TASK)
    result = verify_lean_submission(formal, REFERENCE_PROOF.read_text())
    assert result.status == "verified", result.detail
    assert set(result.axioms) <= {"propext", "Classical.choice", "Quot.sound"}


@requires_dataset
@requires_lean
@pytest.mark.parametrize(
    ("proof_tail", "status"),
    [
        ("  sorry", "uses_sorry"),
        ("  exact _benchmark_target d n hd hn γ f g hγ hγ' hf hg", "uses_sorry"),
        ("  linarith", "compile_error"),
    ],
)
def test_bad_proofs_are_rejected(proof_tail: str, status: str) -> None:
    formal = load_formal_statement(LEAN_TASK)
    header = REFERENCE_PROOF.read_text().split(":= by\n")[0] + ":= by\n"
    result = verify_lean_submission(formal, header + proof_tail)
    assert result.status == status, result.detail


@requires_lean
@requires_dataset
def test_changed_statement_is_rejected() -> None:
    formal = load_formal_statement(LEAN_TASK)
    weakened = "import Mathlib\ntheorem koubbi_2026_lemma_6_bd_sub_b : (1 : ℝ) ≤ 3 := by norm_num"
    assert verify_lean_submission(formal, weakened).status == "statement_mismatch"


# --------------------------------------------------------------------------- LLM judge

import lemma_judge  # noqa: E402


class _FakeJudge:
    name = "fake"
    model = "fake/judge-1"

    def __init__(self, reply: str) -> None:
        self.reply = reply
        self.prompts: list[str] = []

    def generate(self, system: str, prompt: str) -> str:
        self.prompts.append(prompt)
        return self.reply


_VALID_REPLY = json.dumps({
    "verdict": "major_gap",
    "parts": [{"claim": "Gram invariance", "status": "gap"}],
    "first_error": {"quote": "each entry", "explanation": "marginal laws are not enough"},
    "issues": [{"severity": "major", "quote": "each entry", "explanation": "need the joint law"}],
    "summary": "Step 2 uses only marginal laws.",
})


def test_parse_judgment_accepts_fenced_json_and_rejects_bad_verdicts() -> None:
    parsed = lemma_judge.parse_judgment(f"Here you go:\n```json\n{_VALID_REPLY}\n```")
    assert parsed["verdict"] == "major_gap" and parsed["passed"] is False
    # Strict rule: "correct" with a major issue in its own list does not pass.
    contradictory = lemma_judge.parse_judgment(_VALID_REPLY.replace("major_gap", "correct"))
    assert not contradictory["passed"] and contradictory["inconsistent"]
    clean = json.loads(_VALID_REPLY) | {"verdict": "correct", "issues": [], "first_error": None}
    assert lemma_judge.parse_judgment(json.dumps(clean))["passed"]
    minor = clean | {"verdict": "minor_issues",
                     "issues": [{"severity": "minor", "quote": "x", "explanation": "typo"}]}
    assert not lemma_judge.parse_judgment(json.dumps(minor))["passed"]
    with pytest.raises(RuntimeError, match="verdict"):
        lemma_judge.parse_judgment(_VALID_REPLY.replace("major_gap", "looks fine"))
    with pytest.raises(RuntimeError, match="valid JSON"):
        lemma_judge.parse_judgment("The proof is correct.")


@requires_dataset
def test_judge_prompt_has_task_note_reference_and_proof() -> None:
    record = next(r for r in load_dataset(DATASET) if r["id"] == "koubbi-2026-lemma-7")
    reference = lemma_judge.reference_pages(record, Path.cwd())
    assert "[PDF page 41]" in reference
    prompt = lemma_judge.build_judge_prompt(record, "Proof. Trivial.", reference)
    for header in ("TASK CONTEXT:", "TASK STATEMENT:", "CURATOR NOTE", "REFERENCE MATERIAL", "CANDIDATE PROOF:"):
        assert header in prompt
    assert "CURATOR REFERENCE PROOF" not in prompt


@requires_dataset
def test_curator_reference_proof_goes_to_the_judge_but_not_the_prover() -> None:
    record = next(r for r in load_dataset(DATASET) if r["id"] == "koubbi-2026-lemma-2")
    curated = lemma_judge.reference_proof(record, Path.cwd())
    assert "Counterexample" in curated
    prompt = lemma_judge.build_judge_prompt(record, "Proof. Trivial.", "", curated)
    assert "CURATOR REFERENCE PROOF" in prompt and "Counterexample" in prompt
    assert "Counterexample" not in build_prompt(record)


@requires_dataset
def test_judge_cli_saves_json_and_csv(tmp_path: Path, monkeypatch, capsys) -> None:
    import lemma_benchmark

    gen_dir = tmp_path / "generations"
    (gen_dir / "some-model").mkdir(parents=True)
    (gen_dir / "some-model" / "koubbi-2026-lemma-3.md").write_text("Proof. Cite Hanson-Wright.")
    (gen_dir / "some-model" / "koubbi-2026-lemma-6.lean").write_text("-- not judged")
    fake = _FakeJudge(_VALID_REPLY)
    monkeypatch.setattr(lemma_benchmark, "GENERATIONS_DIR", gen_dir)
    monkeypatch.setattr(lemma_benchmark, "JUDGMENTS_DIR", tmp_path / "judgments")
    monkeypatch.setattr(lemma_benchmark, "JUDGMENT_RESULTS_FILE", tmp_path / "judgments.csv")
    monkeypatch.setattr(lemma_judge, "judge_provider", lambda *args: fake)

    assert main(["judge"]) == 0
    assert len(fake.prompts) == 1  # the .lean file is not sent to the judge
    saved = json.loads((tmp_path / "judgments" / "fake_judge-1" / "some-model" / "koubbi-2026-lemma-3.json").read_text())
    assert saved["verdict"] == "major_gap" and saved["judge_model"] == "fake/judge-1"
    assert "major_gap" in (tmp_path / "judgments.csv").read_text()

    # A second run reuses the saved judgment because the proof is unchanged.
    assert main(["judge"]) == 0
    assert len(fake.prompts) == 1
    assert "(cached) major_gap" in capsys.readouterr().out


def test_judge_retries_transient_network_errors(monkeypatch) -> None:
    import httpx

    calls = []

    class Flaky:
        name, model = "flaky", "flaky"

        def generate(self, system: str, prompt: str) -> str:
            calls.append(1)
            if len(calls) < 3:
                raise httpx.ReadTimeout("dropped")
            return "ok"

    import lemma_generate

    monkeypatch.setattr(lemma_generate.time, "sleep", lambda s: None)
    assert lemma_generate.generate_with_retries(Flaky(), "s", "p") == "ok"
    assert len(calls) == 3


@requires_dataset
def test_generate_saves_proof_and_metadata(tmp_path: Path, monkeypatch, capsys) -> None:
    import lemma_benchmark
    import lemma_generate

    class FakeProver:
        name, model, reasoning_effort, last_finish_reason = "openai", "acme/prover-1", "high", "stop"

        def __init__(self) -> None:
            self.calls: list[tuple[str, str]] = []

        def generate(self, system: str, prompt: str) -> str:
            self.calls.append((system, prompt))
            if "Lean" in system:
                return "Here:\n```lean\nimport Mathlib\ntheorem x : True := trivial\n```"
            return "**Proof.** By Step 1 ... $\\blacksquare$"

    prover = FakeProver()

    class FakeFactory:
        def __init__(self, settings) -> None:
            pass

        def build(self, provider, model):
            return prover

    monkeypatch.setattr(lemma_generate, "ProviderFactory", FakeFactory)
    monkeypatch.setattr(lemma_benchmark, "GENERATIONS_DIR", tmp_path)
    summary = tmp_path / "summary.csv"
    monkeypatch.setattr(lemma_benchmark, "GENERATION_SUMMARY_FILE", summary)

    assert main(["generate", "--task", "chambolle-2012-lemma-1"]) == 0
    out = tmp_path / "acme_prover-1"
    assert (out / "chambolle-2012-lemma-1.md").read_text().startswith("**Proof.**")
    meta = json.loads((out / "chambolle-2012-lemma-1.json").read_text())
    assert meta["model"] == "acme/prover-1" and meta["source"] == "api" and not meta["truncated"]
    assert "Papers/Chambolle" not in meta["prompt"]  # source metadata never reaches the model
    # The same proof is typeset for people, with the statement, next to the text for LLMs.
    if meta["pdf_file"] is not None:
        assert (out / "chambolle-2012-lemma-1.pdf").read_bytes().startswith(b"%PDF")
    else:
        assert "XeLaTeX" in meta["render_error"]
    assert "acme/prover-1,chambolle-2012-lemma-1" in summary.read_text()

    # Existing proofs are kept unless --force; Lean mode stores only the extracted code.
    assert main(["generate", "--task", "chambolle-2012-lemma-1"]) == 0
    assert len(prover.calls) == 1
    assert main(["generate", "--task", LEAN_TASK, "--lean"]) == 0
    assert (out / f"{LEAN_TASK}.lean").read_text() == "import Mathlib\ntheorem x : True := trivial\n"
    assert (out / f"{LEAN_TASK}.lean.json").exists()  # does not clash with a written proof's metadata
    # The generated .json sidecar is not mistaken for a proof.
    assert {p.suffix for _, _, p in discover_generations(tmp_path)} == {".md", ".lean"}


def test_judge_reads_statement_and_proof_lines_from_a_latex_source(tmp_path: Path) -> None:
    from lemma_judge import reference_pages

    (tmp_path / "paper.tex").write_text("intro\n\\begin{lemma}A\\end{lemma}\nmiddle\n\\begin{proof}B\\end{proof}\n")
    record = {"source": {"tex": "paper.tex", "statement_lines": [2, 2], "proof_lines": [[4, 4]]}}
    text = reference_pages(record, tmp_path)
    assert "[LaTeX source lines 2-2]\n\\begin{lemma}A" in text and "\\begin{proof}B" in text
    assert "middle" not in text and "intro" not in text
