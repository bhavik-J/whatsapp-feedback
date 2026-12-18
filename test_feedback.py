import pytest

from feedback import Change, Flag, Reading, Result, analyze, check, parse_thread, render, when

SAMPLE = """\
[Mon 10:02] Client: logo thoda bada karo
[Mon 10:03] Client: and the music is too loud
[Mon 14:30] Client: actually music is fine, keep it as is
[Mon 14:31] Client: caption mein offer date galat hai, it's 15th not 12th
[Tue 09:10] Client: approved. just change the end card colour to brand green
"""


def R(id, approves=False, overrides=()):
    return Reading(id=id, english=f"m{id}", approves=approves, overrides=list(overrides))


def C(sources):
    return Change(what="x", sources=list(sources), note="")


def make(readings, changes=(), flags=()):
    return Result(messages=list(readings), changes=list(changes), flags=list(flags), reply="")


def test_parse_sample():
    msgs = parse_thread(SAMPLE)
    assert len(msgs) == 5 and msgs[0] == "[Mon 10:02] Client: logo thoda bada karo"


def test_parse_formats():
    text = ("14/12/26, 10:02 - Priya: logo bada karo\nand brighter\n"
            "[14/12/26, 10:05:01 AM] Rahul: music low\n\n")
    assert parse_thread(text) == ["14/12/26, 10:02 - Priya: logo bada karo\nand brighter",
                                  "[14/12/26, 10:05:01 AM] Rahul: music low"]


def test_parse_ios_media_line():  # iOS marks attachment lines with an invisible U+200E
    text = "[14/12/26, 10:02:00 AM] Priya: logo bada karo\n\u200e[14/12/26, 10:03:00 AM] Priya: \u200eaudio omitted"
    assert len(parse_thread(text)) == 2


def test_flags_android_attachment():
    r = make([R(1)])
    check(r, ["14/12/26, 10:03 - Priya: PTT-20261214-WA0002.opus (file attached)"])
    assert any(f.ids == [1] for f in r.flags)


def test_parse_empty():
    assert parse_thread("  \n\n") == []


def test_adds_reversal_flag():  # M3 overrides M2, model forgot to flag it
    r = make([R(1), R(2), R(3, overrides=[2])])
    check(r, ["a", "b", "c"])
    assert any({2, 3} <= set(f.ids) and f.issue.startswith("[rule]") for f in r.flags)


def test_no_duplicate_when_model_flagged():
    r = make([R(1), R(2), R(3, overrides=[2])], flags=[Flag(ids=[2, 3], issue="music reversed")])
    check(r, ["a", "b", "c"])
    assert len(r.flags) == 1


def test_adds_approval_flag():  # approval and a new change in the same message
    r = make([R(1), R(2, approves=True)], changes=[C([2])])
    check(r, ["a", "b"])
    assert any(2 in f.ids for f in r.flags)


def test_no_approval_flag_for_earlier_change():
    r = make([R(1), R(2, approves=True)], changes=[C([1])])
    check(r, ["a", "b"])
    assert r.flags == []


def test_warns_withdrawn_change():
    r = make([R(1), R(2, overrides=[1])], changes=[C([1])])
    assert any("withdrawn" in w for w in check(r, ["a", "b"]))


def test_warns_on_bad_ids():
    r = make([R(1)], changes=[C([9])])
    assert any("M9" in w for w in check(r, ["a"]))


def test_warns_on_forward_override():
    r = make([R(1, overrides=[2]), R(2)])
    assert check(r, ["a", "b"]) != []


def test_flags_media():
    r = make([R(1), R(2)])
    check(r, ["[Mon 18:00] Client: <Media omitted>", "b"])
    assert any(f.ids == [1] for f in r.flags)


def test_when():
    assert when("[Mon 10:02] Client: hi") == "Mon 10:02"
    assert when("14/12/26, 10:02 - Priya: hi") == "14/12/26, 10:02"


def test_render_sections():
    r = make([R(1), R(2)], changes=[Change(what="Logo bigger", sources=[1], note="no size")],
             flags=[Flag(ids=[2], issue="check")])
    out = render(["[Mon 10:02] C: a", "[Mon 10:03] C: b"], r, [])
    heads = ["CHANGES FOR EDITOR", "FLAGS", "REPLY TO CLIENT", "HOW EACH MESSAGE WAS READ", "CHECKS"]
    assert [out.index(h) for h in heads] == sorted(out.index(h) for h in heads)
    assert "1. Logo bigger [Mon 10:02]" in out and "no size" in out


def test_analyze_empty_exits():
    with pytest.raises(SystemExit):
        analyze("   \n")


def test_score_reports_missing_flag():
    from eval import score

    r = make([R(1), R(2)], changes=[Change(what="Logo bigger", sources=[1], note="")])
    fails = score(r, {"changes": (1, 1), "mention": ["logo"], "flags": [{1, 2}]})
    assert len(fails) == 1 and "flag" in fails[0]
