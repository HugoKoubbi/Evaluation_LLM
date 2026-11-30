import json
import sys
from pathlib import Path

import pytest

from paper_review.cli import main
from paper_review.judge import DETAILED_RUBRIC_VERSION, FOCUS_SCORES, SCORES, judge_review
from paper_review.render import page_count
from paper_review.prompt import DEFAULT_SKILLS, SYSTEM_PROMPT, review_system_prompt


def test_cli_tracks_skilled_and_baseline_reviews(monkeypatch, tmp_path: Path, capsys) -> None:
    paper = tmp_path / "sample.pdf"
    paper.write_bytes(b"source PDF")
    runs = tmp_path / "runs"
    monkeypatch.setattr("paper_review.cli.load_dotenv", lambda: None)
    monkeypatch.setenv("PAPER_REVIEW_RUNS_DIR", str(runs))
    monkeypatch.setenv("OPENAI_API_KEY", "dummy")
    monkeypatch.setenv("OPENAI_MODEL", "review-model")
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.delenv("OPENROUTER_MODEL", raising=False)
    monkeypatch.setattr("paper_review.evaluate.extract_paper_text", lambda _: "Theorem 1.")
    monkeypatch.setattr(
        "paper_review.judge.extract_paper_text",
        lambda path: "[PDF page 1] Theorem 1." if path.read_bytes() == b"source PDF" else "",
    )
    monkeypatch.setattr("paper_review.evaluate.render_review", lambda _: b"rendered review")
    monkeypatch.setattr("paper_review.evaluate.page_count", lambda _: 1)
    review = "word " * 550
    review_systems = []
    judge_models = []

    def generate(provider, system, prompt):
        if provider.model == "review-model":
            review_systems.append(system)
            assert "PAPER TEXT:\nTheorem 1." in prompt
            return review
        judge_models.append(provider.model)
        assert "[PDF page 1] Theorem 1." in prompt
        assert f"REVIEW TO ASSESS:\n{review}" in prompt
        return json.dumps({
            **dict.fromkeys(SCORES, 4),
            "notes": "Grounded in the source.",
            "evidence": dict.fromkeys(FOCUS_SCORES, "Discusses Theorem 1 on PDF page 1."),
        })

    monkeypatch.setattr("paper_review.providers.OpenAICompatibleProvider.generate", generate)

    command = [
        "paper-review", "evaluate", str(paper), "--provider", "openai",
        "--judge-provider", "openai", "--judge-model", "judge-model",
    ]
    monkeypatch.setattr(sys, "argv", command)
    main()
    monkeypatch.setattr(sys, "argv", [*command, "--no-skills"])
    main()

    assert all(f"## {skill}" in review_systems[0] for skill in DEFAULT_SKILLS)
    assert review_systems[1] == SYSTEM_PROMPT
    assert judge_models == ["judge-model", "judge-model"]
    metadata = [json.loads(path.read_text()) for path in runs.rglob("metadata.json")]
    assert {tuple(run["review_skills"]) for run in metadata} == {(), DEFAULT_SKILLS}
    assert {run["system_prompt"] for run in metadata} == set(review_systems)

    capsys.readouterr()
    monkeypatch.setattr(sys, "argv", ["paper-review", "monitor", "--paper", paper.name])
    main()
    output = capsys.readouterr().out
    assert "2 run(s)" in output
    assert "Skills: baseline" in output
    assert "Skills: error-checking, critique, perspective, improvements" in output
    assert output.count("4 4 4 4 (accuracy 4, judge judge-model)") == 2
    assert output.count("Format: pass") == 2

    next(runs.rglob("review.txt")).write_text("Edited review")
    main()
    assert "review changed since judging" in capsys.readouterr().out


def test_custom_review_skill(tmp_path: Path) -> None:
    path = tmp_path / "boundary-cases.md"
    path.write_text("Check the endpoints of the claimed interval.")
    system, names = review_system_prompt(("critique", str(path)))
    assert names == ("critique", "boundary-cases")
    assert "Check the endpoints of the claimed interval." in system
    assert "## perspective" not in system


def test_cli_detailed_batch_renders_and_judges_multiple_pages(monkeypatch, tmp_path, capsys):
    paper = tmp_path / "paper.pdf"
    paper.write_bytes(b"source PDF")
    runs = tmp_path / "runs"
    monkeypatch.setattr("paper_review.cli.load_dotenv", lambda: None)
    monkeypatch.setenv("PAPER_REVIEW_RUNS_DIR", str(runs))
    monkeypatch.setenv("OPENAI_API_KEY", "dummy")
    monkeypatch.setenv("OPENAI_MODEL", "judge-model")
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.delenv("OPENROUTER_MODEL", raising=False)
    monkeypatch.setattr("paper_review.evaluate.extract_paper_text", lambda _: "Theorem 1.")
    monkeypatch.setattr("paper_review.judge.extract_paper_text", lambda _: "Theorem 1.")
    review = "Method\n" + ("This proof step uses the stated nondegeneracy assumption. " * 185)

    def generate(provider, system, prompt):
        if provider.model == "judge-model":
            assert "Evaluate a detailed review" in system
            assert "recomputation of key steps" in system
            return json.dumps({
                **dict.fromkeys(SCORES, 4),
                "notes": "The proof uses nondegeneracy.",
                "evidence": dict.fromkeys(FOCUS_SCORES, "Discusses Theorem 1."),
            })
        assert "Recompute at least two consequential steps" in system
        assert "**Possible proof gap" in system
        assert "**Evidence.**" in system and "**Impact.**" in system
        assert "Text extraction uncertainty" in system
        assert "1,200–1,800 words" in prompt
        assert "PAPER TEXT:\nTheorem 1." in prompt
        return review

    monkeypatch.setattr("paper_review.providers.OpenAICompatibleProvider.generate", generate)
    monkeypatch.setattr(sys, "argv", [
        "paper-review", "evaluate-all", str(paper), "--model", "z-ai/glm-5.3",
        "--detailed", "--judge-provider", "openai",
    ])
    main()

    run = next(runs.rglob("metadata.json")).parent
    metadata = json.loads((run / "metadata.json").read_text())
    judgment = json.loads((run / "judge.json").read_text())
    assert metadata["review_mode"] == "detailed"
    assert metadata["valid"] is True
    assert metadata["pages"] > 1
    assert (run / "review.txt").read_text() == review
    assert judgment["rubric_version"] == DETAILED_RUBRIC_VERSION

    monkeypatch.setattr(sys, "argv", ["paper-review", "monitor"])
    main()
    output = capsys.readouterr().out
    assert "Mode: detailed" in output
    assert "4 4 4 4 (accuracy 4, judge judge-model)" in output

    pdf = tmp_path / "rerender.pdf"
    monkeypatch.setattr(sys, "argv", [
        "paper-review", "render", str(run / "review.txt"), "--detailed", "--output", str(pdf),
    ])
    main()
    assert page_count(pdf.read_bytes()) == metadata["pages"]


def test_judge_rejects_boolean_scores_and_preserves_saved_judgment(
    monkeypatch, tmp_path: Path
) -> None:
    (tmp_path / "review.txt").write_text("review")
    (tmp_path / "paper.pdf").write_bytes(b"paper")
    existing = tmp_path / "judge.json"
    existing.write_text('{"previous": "judgment"}')
    monkeypatch.setattr("paper_review.judge.extract_paper_text", lambda _: "paper text")

    class Judge:
        name = "test"

        def generate(self, system: str, prompt: str) -> str:
            return json.dumps({**dict.fromkeys(SCORES, 3), "accuracy": True})

    with pytest.raises(RuntimeError, match="integer scores"):
        judge_review(tmp_path, Judge())
    assert json.loads(existing.read_text()) == {"previous": "judgment"}


def test_prompts_require_consistency_audit_and_flag_extraction() -> None:
    from paper_review.prompt import EXTRACTION_NOTE, build_prompt

    for detailed in (False, True):
        prompt = build_prompt("[PDF page 1]\nTheorem 1.", detailed=detailed)
        assert EXTRACTION_NOTE in prompt
        assert prompt.endswith("PAPER TEXT:\n[PDF page 1]\nTheorem 1.")
        system, _ = review_system_prompt(("error-checking",), detailed=detailed)
        assert "Statement versus proof" in system
        assert "Cross-references" in system
        assert "Text extraction uncertainty" in system


def test_system_prompts_address_human_readers() -> None:
    from paper_review.prompt import DETAILED_SYSTEM_PROMPT, READER_GUIDANCE

    assert READER_GUIDANCE in SYSTEM_PROMPT
    assert READER_GUIDANCE in DETAILED_SYSTEM_PROMPT
    assert "read by human mathematicians" in READER_GUIDANCE
