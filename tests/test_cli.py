import argparse
from datetime import datetime, timedelta, timezone

from issue_scout.cli import build_parser, color, ignored_repo_options, ignored_search_options, report_to_dict, wants_color
from issue_scout.scout import Issue, Policy, RepoReport, keep_issue, lit


def _args(**kw):
    base = dict(no_color=False, color="auto")
    base.update(kw)
    return argparse.Namespace(**base)


def test_color_wraps_only_when_enabled():
    assert color("hi", "32", False) == "hi"
    assert color("hi", "32", True) == "\033[32mhi\033[0m"


def test_wants_color_flags():
    assert wants_color(_args(color="always"))
    assert not wants_color(_args(color="never"))
    assert not wants_color(_args(color="always", no_color=True))


def test_lit_escapes_graphql_strings():
    assert lit('say "hi"') == '"say \\"hi\\""'
    assert lit("a\nb") == '"a\\nb"'


def _issue(days_old=1, comments=0, assigned=False, open_prs=None):
    created = datetime.now(timezone.utc) - timedelta(days=days_old)
    return Issue("o/r", 1, "t", "u", created, comments, assigned, [], open_prs=open_prs or [])


def test_keep_issue_filters_age_and_comments():
    kw = dict(max_age_days=7, max_comments=2, include_claimed=False)
    assert keep_issue(_issue(), **kw)
    assert not keep_issue(_issue(days_old=10), **kw)
    assert not keep_issue(_issue(comments=3), **kw)


def test_keep_issue_claimed_only_when_asked():
    claimed = _issue(assigned=True)
    assert not keep_issue(claimed, max_age_days=7, max_comments=2, include_claimed=False)
    assert keep_issue(claimed, max_age_days=7, max_comments=2, include_claimed=True)
    assert _issue(open_prs=["#5"]).claimed


def test_parser_accepts_repos_and_repeatable_languages():
    a = build_parser().parse_args(["owner/repo", "-l", "python", "-l", "rust"])
    assert a.repos == ["owner/repo"]
    assert a.language == ["python", "rust"]


def test_parser_rejects_out_of_range_numbers(capsys):
    import pytest

    # GitHub's GraphQL API caps `first` at 100, so a bigger --fetch failed for every repo.
    with pytest.raises(SystemExit):
        build_parser().parse_args(["o/r", "--fetch", "150"])
    assert "between 1 and 100" in capsys.readouterr().err
    for argv in (["o/r", "--fetch", "0"], ["--top", "0"],
                 ["--per-repo", "-1"], ["--max-comments", "x"]):
        with pytest.raises(SystemExit):
            build_parser().parse_args(argv)
    a = build_parser().parse_args(["o/r", "--fetch", "100", "--top", "3", "--per-repo", "0"])
    assert (a.fetch, a.top, a.per_repo) == (100, 3, 0)


def test_days_must_be_positive_and_repos_need_an_owner(capsys):
    import pytest

    for argv in (["--days", "0"], ["--days", "-3"], ["--days", "nan"], ["--days", "inf"], ["--days", "1e9"],
                 ["--min-stars", "-1"]):
        with pytest.raises(SystemExit):
            build_parser().parse_args(argv)
    assert "more than 0" in capsys.readouterr().err
    assert build_parser().parse_args(["--days", "0.5"]).days == 0.5
    with pytest.raises(SystemExit):
        build_parser().parse_args(["--days", "inf"])
    assert "at most" in capsys.readouterr().err
    assert build_parser().parse_args(["--days", "3650"]).days == 3650
    with pytest.raises(SystemExit):
        build_parser().parse_args(["pytest"])
    assert "not owner/name" in capsys.readouterr().err
    for bad in ("a/b/c", "/pytest", "pytest/"):
        with pytest.raises(SystemExit):
            build_parser().parse_args([bad])
    a = build_parser().parse_args(["https://github.com/pytest-dev/pytest", "o/r/"])
    assert a.repos == ["pytest-dev/pytest", "o/r"]


def test_repo_names_accept_pasted_github_links(capsys):
    import pytest

    from issue_scout.cli import repo_name

    for text in ("https://github.com/pytest-dev/pytest.git", "http://github.com/pytest-dev/pytest",
                 "github.com/pytest-dev/pytest", "https://www.github.com/pytest-dev/pytest/",
                 "git@github.com:pytest-dev/pytest.git", "https://github.com/pytest-dev/pytest/issues/12",
                 "https://github.com/pytest-dev/pytest?tab=readme", "pytest-dev/pytest.git"):
        assert repo_name(text) == "pytest-dev/pytest", text
    for bad in ("https://github.com/pytest-dev", "https://gitlab.com/a/b", "a/.git"):
        with pytest.raises(argparse.ArgumentTypeError):
            repo_name(bad)


def test_repo_names_with_stray_characters_are_refused():
    import pytest

    from issue_scout.cli import repo_name

    for bad in ("pytest-dev/pytest,", "Textualize/rich)", "pytest dev/pytest", "owner/na me", "-x/y", "a/.."):
        with pytest.raises(argparse.ArgumentTypeError, match="characters"):
            repo_name(bad)
    for good in ("Kludex/starlette", "a-b/c.d_e-f", "x/.github"):
        assert repo_name(good) == good


def test_repeated_repos_are_scanned_once_whatever_the_case():
    from issue_scout.cli import unique_repos

    assert unique_repos(["Textualize/Rich", "pytest-dev/pytest", "textualize/rich", "pytest-dev/pytest"]) == [
        "Textualize/Rich", "pytest-dev/pytest"]


def test_readme_documents_every_option():
    from pathlib import Path

    readme = (Path(__file__).resolve().parent.parent / "README.md").read_text(encoding="utf-8")
    options = {opt for action in build_parser()._actions for opt in action.option_strings if opt.startswith("--")}
    missing = sorted(opt for opt in options - {"--help"} if f"`{opt}`" not in readme)
    assert not missing, f"options missing from the README table: {missing}"


def test_repo_json_follows_top_and_policy_only():
    issues = [Issue("o/r", n, "t", "u", datetime.now(timezone.utc), 0, False, []) for n in (1, 2, 3)]
    report = RepoReport("o/r", 10, Policy("none"), issues)
    assert [i["number"] for i in report_to_dict(report)["issues"]] == [1, 2, 3]  # no --top: all
    assert [i["number"] for i in report_to_dict(report, top=2)["issues"]] == [1, 2]
    only = report_to_dict(report, top=2, policy_only=True)
    assert only["issues"] == [] and only["policy"]["verdict"] == "none"


def test_repo_json_hides_excluded_policies_unless_asked():
    issues = [Issue("o/r", n, "t", "u", datetime.now(timezone.utc), 0, False, []) for n in (1, 2)]
    banned = RepoReport("o/r", 10, Policy("banned"), issues)
    assert report_to_dict(banned)["issues"] == []
    assert report_to_dict(banned)["policy"]["verdict"] == "banned"
    assert [i["number"] for i in report_to_dict(banned, all_policies=True)["issues"]] == [1, 2]


def test_ignored_search_options_lists_only_changed_search_flags():
    p = build_parser()
    assert ignored_search_options(p.parse_args(["o/r"]), p) == []
    # --days and --top apply to named repos too, so they are not reported.
    assert ignored_search_options(p.parse_args(["o/r", "--days", "5", "--top", "3"]), p) == []
    a = p.parse_args(["o/r", "-l", "rust", "--min-stars", "100", "--any-script", "--query", "org:x"])
    assert ignored_search_options(a, p) == ["--language", "--min-stars", "--any-script", "--query"]
    # Passing a search option at its default value changes nothing, so it is not reported either.
    assert ignored_search_options(p.parse_args(["o/r", "--strategy", "both"]), p) == []


def test_ignored_repo_options_lists_only_changed_repo_flags():
    p = build_parser()
    assert ignored_repo_options(p.parse_args([]), p) == []
    # Options both modes use are never reported.
    assert ignored_repo_options(p.parse_args(["--days", "5", "--top", "3", "--json"]), p) == []
    assert ignored_repo_options(p.parse_args(["--policy-only", "--fetch", "10"]), p) == ["--fetch", "--policy-only"]
    # The default value given out loud changes nothing, so it isn't reported.
    assert ignored_repo_options(p.parse_args(["--fetch", "40"]), p) == []
