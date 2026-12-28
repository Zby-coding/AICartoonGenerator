import copy
import unittest

from p22_recovery import check_redo
from p22_evidence import check_take


class RecoveryTests(unittest.TestCase):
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
