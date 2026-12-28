import copy
import unittest

from p22_timeline import check_edit


class TimelineTests(unittest.TestCase):
    def test_only_the_requested_trim_hold_loop_and_versions_can_change(self):
        original = dict(ratio=0, shots=[
            dict(seconds=5, offset=0, tail="hold", board=f"b{i}", clip=f"v{i}", caption=f"第{i}镜")
            for i in range(1,7)])
        cut = copy.deepcopy(original)
        shots = cut["shots"]
        shots[0].update(seconds=3, offset=.5)
        shots[2].update(seconds=6)
        shots[3].update(seconds=6, tail="loop")
        del shots[5]["clip"]
        check_edit(cut, original, "new", final=False)
        with self.assertRaises(ValueError):
            check_edit(cut, original, "new", final=True)
        shots[4]["clip"], shots[5]["clip"] = "new", "v6"
        check_edit(cut, original, "new", final=True)
        for pos, field, value in [(0,"offset",0), (1,"caption","错位"), (2,"tail","loop"),
                                  (3,"tail","hold"), (4,"clip","v5"), (5,"board","b2")]:
            bad = copy.deepcopy(cut)
            bad["shots"][pos][field] = value
            with self.subTest(pos=pos), self.assertRaises(ValueError):
                check_edit(bad, original, "new", final=True)
