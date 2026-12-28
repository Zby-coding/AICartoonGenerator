import copy
import unittest

from p22_recovery import check_redo, check_restore
from p22_evidence import check_take


class RecoveryTests(unittest.TestCase):
    def test_refresh_requires_the_same_project_and_monotonic_progress(self):
        job = dict(id="first", status="running", step=4, total=12)
        cut = dict(motion="抬头", selected="v1", job=job)
        before = dict(shots=[dict(cut=cut)])
        after = copy.deepcopy(before)
        recovered = after["shots"][0]["cut"]
        recovered["job"]["step"] = 5
        check_restore(before, after)
        for bad in (dict(motion="转身"), dict(selected="v2"), dict(job=dict(job, step=3)),
                    dict(job=dict(job, total=20)), dict(job=dict(job, id="other"))):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                check_restore(before, dict(shots=[dict(cut={**cut, **bad})]))

    def test_drafts_are_never_formal_takes(self):
        draft = dict(request=dict(model="wan", profile="draft"))
        with self.assertRaisesRegex(ValueError, "试片"):
            check_take(None, draft, dict(status="success", model="wan"))

    def test_retry_only_appends_to_the_failed_shot(self):
        cut = dict(selected="first", takes=[dict(id="first")], nextVersion=2,
                   motion="回头", job=dict(status="failed", id="failed"))
        before = [dict(cut=cut), dict(caption="保留")]
        after = copy.deepcopy(before)
        new = after[0]["cut"]
        del new["job"]
        new["takes"].append(dict(id="retry", version=2))
        new["nextVersion"] = 3
        check_redo(before, after, 1, "retry")
        for bad in (dict(selected="retry"), dict(takes=new["takes"][1:]), dict(nextVersion=2)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                check_redo(before, [dict(cut={**new, **bad}), after[1]], 1, "retry")
        with self.assertRaises(ValueError):
            check_redo(before, [after[0], {}], 1, "retry")
        with self.assertRaises(ValueError):
            check_redo(before, after, 1, "duplicate")
