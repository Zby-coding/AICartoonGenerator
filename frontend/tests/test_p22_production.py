"""Production evidence checks. Only temporary, synthetic data, no model calls."""
import json
from pathlib import Path
import tempfile
import unittest

from PIL import Image

from p22_production import SPEC_PATH, audit_production
from p22_performance import diagnose
from manai.metrics import checksum
from manai.pipeline import read, save


class ProductionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)/("p22-studio-"+"a"*32)
        self.root.mkdir()

        spec = SPEC_PATH.read_text("utf8")
        synopsis = spec.split("### 4.2 故事概要")[1].split("### 4.3")[0].strip()
        title = spec.split("- 名称：《")[1].split("》")[0]
        role_table = spec.split("### 4.3")[1].split("### 4.4")[0]
        self.profile = dict(line.strip("| ").split(" | ") for line in role_table.splitlines()
                            if line.startswith("| ") and " | " in line)
        character = "，".join(self.profile[k] for k in ("姓名", "年龄", "身份", "外貌", "服装", "性格"))
        self.config = dict(style="film", ratio="16:9", model="wan", select=[1,2,3,4,5,6], compare=[2,5],
                           story=synopsis, character=character, title=title,
                           framing=["远景","近景","特写","中景","近景","远景"],
                           shots=[dict(prompt=f"潮起{i}", cue=dict(presence=presence, scene="海边", prop="伞"))
                                  for i, presence in enumerate(("none","actor","hands","back","actor","none"))])
        for shot in self.config["shots"][2:5]:
            prop = self.profile["核心道具"]
            shot["cue"]["prop"] = prop[:-1]+"油"+prop[-1]+"，弧形提手"
            shot["prompt"] += "，提起"+prop
        self.data = dict(status="complete", batch=self.root.name, config=self.config, versions={}, shots={},
                         attempts={"export":[dict(status="success", request={}, file="movie.mp4", sha256="-")]},
                         submissions=[dict(mode="episode", model="wan", shots=[1,2,3,4,5,6]),
                                      dict(mode="single", model="h3", shots=[2]),
                                      dict(mode="single", model="h3", shots=[5])])

    def test_existing_supplement_cannot_be_promoted(self):
        save(self.root/"acceptance.json", dict(status="pass", jobs={}, exports=[]))
        report = audit_production(self.root, {})
        self.assertEqual(report["status"], "failed")
        self.assertEqual(report["counts"], {"wan":0, "h3":0})
        self.assertIn("工作台", report["errors"][0])

    def test_expected_matrix_and_original_config_are_required(self):
        for changes in [dict(ratio="9:16"), dict(style="anime"), dict(compare=[1,5]),
                        dict(select=[1,2,3,4,5,5]), dict(model="h3")]:
            with self.subTest(changes=changes):
                wrong = dict(self.config, **changes)
                save(self.root/"acceptance.json", dict(self.data, config=wrong))
                self.assertIn("矩阵", audit_production(self.root, wrong)["errors"][0])
        save(self.root/"acceptance.json", self.data)
        self.assertIn("输入", audit_production(self.root, dict(self.config, story="不同"))["errors"][0])

    def test_anime_audit_never_counts_a_live_action_project(self):
        self.choices()
        report = audit_production(self.root, self.config, production="A02")
        self.assertEqual(report["production"], "A02")
        self.assertIn("矩阵", report["errors"][0])
        self.config["style"] = "anime"
        save(self.root/"acceptance.json", self.data)
        report = audit_production(self.root, self.config, production="A02")
        self.assertIn("工作台项目", report["errors"][0])
        self.assertEqual(report["counts"], dict(wan=0, h3=0))

    def test_split_submissions_do_not_show_continuous_generation(self):
        self.data["submissions"][:1] = [dict(mode="single", model="wan", shots=[n]) for n in range(1, 7)]
        save(self.root/"acceptance.json", self.data)
        self.assertIn("整集", audit_production(self.root, self.config)["errors"][0])

    def test_draft_request_never_counts_as_a_production_take(self):
        self.queue()
        attempt = self.data["attempts"]["2.video"][0]
        attempt["request"]["profile"] = "draft"
        path = self.root/attempt["id"]/"job.json"
        save(path, dict(read(path), request=attempt["request"]))
        save(self.root/"acceptance.json", self.data)
        result = audit_production(self.root, self.config)
        self.assertIn("试片", result["errors"][0])
        self.assertEqual(result["counts"], {"wan":0, "h3":0})

    def test_portrait_preserves_original_shot_numbers_through_rollback(self):
        self.config.update(ratio="9:16", select=[4,5], compare=[5])
        self.data["submissions"] = [dict(mode="episode", model="wan", shots=[4,5]),
                                    dict(mode="single", model="h3", shots=[5])]
        self.performance()
        result = audit_production(self.root, self.config, production="A03")
        self.assertEqual([row["number"] for row in result["queue"]], [4,5,5], result["errors"])
        self.assertIn("预检", result["errors"][0])
        self.assertEqual(result["counts"], {"wan":0, "h3":0})
        path = self.root/"anime-design.json"
        snapshot = read(path)
        snapshot["shots"][0]["prompt"] = "变更"
        save(path, snapshot)
        self.assertIn("第 4 镜", audit_production(self.root, self.config, production="A03")["errors"][0])
        path = self.root/"adopt-5-v2.json"
        snapshot = read(path)
        item = snapshot["origins"][0]["localStorage"][0]
        db = json.loads(item["value"])
        db["list"][0]["shots"][1]["cut"]["selected"] = "错误版本"
        item["value"] = json.dumps(db)
        save(path, snapshot)
        self.assertIn("第 5 镜", audit_production(self.root, self.config, production="A03")["errors"][0])

    def test_square_anime_requires_native_boards_and_h3_on_original_shot_two(self):
        self.config.update(style="anime", ratio="1:1", select=[2,3], compare=[2])
        self.data["submissions"] = [dict(mode="episode", model="wan", shots=[2,3]),
                                    dict(mode="single", model="h3", shots=[2])]
        self.performance()
        result = audit_production(self.root, self.config, production="A04")
        self.assertEqual([row["number"] for row in result["queue"]], [2,3,2], result["errors"])
        self.assertIn("预检", result["errors"][0])
        self.data["submissions"][1]["shots"] = [3]
        save(self.root/"acceptance.json", self.data)
        self.assertIn("H3", audit_production(self.root, self.config, production="A04")["errors"][0])
        self.data["submissions"][1]["shots"] = [2]
        board = self.data["attempts"]["3.board"][0]
        board["request"]["ratio"] = 0
        path = self.root/board["id"]/"job.json"
        save(path, dict(read(path), request=board["request"]))
        save(self.root/"acceptance.json", self.data)
        self.assertIn("分镜任务", audit_production(self.root, self.config, production="A04")["errors"][0])

    def queue(self):
        selected = self.config["select"]
        arrival = [2,1,3,5,4,6] if len(selected) == 6 else selected
        for index, n in enumerate(arrival + self.config["compare"]):
            uid = f"{index+100:032x}"
            model = "wan" if index < len(selected) else "h3"
            req = dict(kind="video", id=uid, board=f"{n:032x}", motion="水面波动", model=model)
            created = 100+index/10 if model == "wan" else 100+index*20
            metrics = dict(queue_s=100+index*20-created, peak_gpu_mib=7250, min_available_mib=4080)
            folder = self.root/uid
            folder.mkdir()
            save(folder/"job.json", dict(id=uid, request=req, status="success", kind="video", pid=99,
                                         seed=index, performance=metrics, created=created, seconds=18.5))
            self.data["attempts"].setdefault(f"{n}.video", []).append(
                dict(id=uid, request=req, status="success", file=f"{uid}/result.mp4"))
            self.data["shots"].setdefault(str(n), dict(board=req["board"], takes=[], motion=req["motion"]))["takes"].append(uid)
        save(self.root/"acceptance.json", self.data)

    def test_queue_reports_actual_execution_order_and_rejects_overlap(self):
        self.queue()
        path = self.root/f"{105:032x}"/"job.json"
        save(path, dict(read(path), seconds=25))
        report = audit_production(self.root, self.config)
        self.assertEqual([row["number"] for row in report["queue"]], [2,1,3,5,4,6,2,5])
        self.assertIn("重叠", report["errors"][0])
        self.assertEqual(report["counts"], dict(wan=0, h3=0))

    def test_recorded_restart_after_wan_keeps_diagnostics_and_continuity(self):
        self.queue()
        path = self.root/f"{107:032x}"/"job.json"
        save(path, dict(read(path), pid=100))
        self.assertIn("恢复", audit_production(self.root, self.config)["errors"][0])
        previous = dict(self.data, status="failed", submissions=self.data["submissions"][:2],
                        errors=[dict(stage="generate", error="服务断开")])
        name = "interrupted-"+"a"*32+".json"
        save(self.root/name, previous)
        self.data["recoveries"] = [dict(file=name, errors=previous["errors"])]
        save(self.root/"acceptance.json", self.data)
        result = audit_production(self.root, self.config)
        self.assertIn("adoptions", result["errors"][0])
        self.assertEqual(result["recoveries"], self.data["recoveries"])
        self.assertTrue(result["recovery_review_required"])
        middle = self.root/f"{102:032x}"/"job.json"
        save(middle, dict(read(middle), pid=101))
        self.assertIn("连续", audit_production(self.root, self.config)["errors"][0])

    def test_unreported_job_cannot_hide_a_duplicate(self):
        self.queue()
        folder = self.root/("b"*32)
        folder.mkdir()
        save(folder/"job.json", dict(id=folder.name, kind="video", status="failed"))
        self.assertIn("未关联", audit_production(self.root, self.config)["errors"][0])

    def choices(self):
        self.queue()
        numbers = self.config["select"]
        order = [self.data["shots"][str(n)] for n in numbers]
        baseline = [s["takes"][0] for s in order]
        changes = self.data["adoptions"] = []
        for pos, (i, shot) in enumerate(zip(numbers, order)):
            self.data["versions"][str(i)] = [1]
            if i in self.config["compare"]:
                for v in (2,1):
                    current = baseline.copy()
                    current[pos] = shot["takes"][v-1]
                    changes.append(dict(number=i, version=v, selected=current))
                    self.data["versions"][str(i)].append(v)
        shots = [dict(job=dict(id=s["board"]), cut=dict(selected=s["takes"][0], motion=s["motion"],
                      takes=[dict(id=uid, version=v, model="wan" if v==1 else "h3",
                                  motion=s["motion"], board=s["board"]) for v,uid in enumerate(s["takes"],1)]),
                      seconds=5, scale=self.config["framing"][n-1], **self.config["shots"][n-1])
                 for s,n in zip(order, numbers)]
        role, look = self.config["character"].split("，", 1)
        project = dict(idea=self.config["story"], title=self.config["title"], role=role, look=look,
                       type=int(self.config["style"] == "anime"), engine=2, ratio=self.ratio, shots=shots, character={"id":"c"*32})
        item = dict(name="manai.design.v1", value=json.dumps(dict(current=0, list=[project])))
        save(self.root/"adopted.json", dict(origins=[dict(localStorage=[item])]))
        self.style_snapshots(project)
        for change in changes:
            for shot, selected in zip(shots, change["selected"]):
                shot["cut"]["selected"] = selected
            item["value"] = json.dumps(dict(current=0, list=[project]))
            name = f"adopt-{change['number']}-v{change['version']}.json"
            save(self.root/name, dict(origins=[dict(localStorage=[item])]))
        save(self.root/"acceptance.json", self.data)

    def style_snapshots(self, project):
        style = self.config["style"]
        alternate = "film" if style == "anime" else "anime"
        for phase in ("design", "adopted"):
            before = dict(project)
            if phase == "design":
                before["shots"] = [dict(s, cut={"motion":s["cut"]["motion"]}) for s in project["shots"]]
            save(self.root/f"{style}-{phase}.json", before)
            item = dict(name="manai.design.v1", value=json.dumps(dict(current=0, list=[before])))
            save(self.root/f"{phase}-state.json", dict(origins=[dict(localStorage=[item])]))
            other = dict(before, type=1-before["type"], shots=[])
            other["otherCharacter"] = other.pop("character")
            for shot in before["shots"]:
                changed = dict(shot)
                changed["otherJob"] = changed.pop("job")
                changed["otherCut"] = changed.pop("cut")
                other["shots"].append(changed)
            save(self.root/f"{alternate}-{phase}.json", other)

    def test_style_switch_must_preserve_role_lantern_and_separate_versions(self):
        self.config["style"] = "anime"
        self.choices()
        for phase, error in [("design", "角色"), ("adopted", "4 镜")]:
            path = self.root/f"film-{phase}.json"
            original = read(path)
            snapshot = read(path)
            if phase == "design":
                snapshot["look"] = "不同造型"
            else:
                snapshot["shots"][3]["cue"]["prop"] = ""
            save(path, snapshot)
            report = audit_production(self.root, self.config, production="A02")
            self.assertIn(error, report["errors"][0])
            save(path, original)
        path = self.root/"film-adopted.json"
        snapshot = read(path)
        snapshot["shots"][1]["cut"] = snapshot["shots"][1]["otherCut"]
        save(path, snapshot)
        report = audit_production(self.root, self.config, production="A02")
        self.assertIn("2 镜", report["errors"][0])

    def remove_comparison_take(self, path):
        state = read(path)
        item = state["origins"][0]["localStorage"][0]
        db = json.loads(item["value"])
        db["list"][0]["shots"][4]["cut"]["takes"].pop()
        item["value"] = json.dumps(db)
        save(path, state)

    def test_switch_back_must_restore_all_versions(self):
        self.config["style"] = "anime"
        self.choices()
        self.remove_comparison_take(self.root/"adopted-state.json")
        report = audit_production(self.root, self.config, production="A02")
        self.assertIn("5 镜", report["errors"][0])
        self.assertEqual(report["counts"], dict(wan=0, h3=0))

    def test_switch_back_must_not_copy_anime_portrait_to_live_action(self):
        self.config["style"] = "anime"
        self.choices()
        path = self.root/"design-state.json"
        state = read(path)
        item = state["origins"][0]["localStorage"][0]
        db = json.loads(item["value"])
        project = db["list"][0]
        project["otherCharacter"] = project["character"]
        item["value"] = json.dumps(db)
        save(path, state)
        report = audit_production(self.root, self.config, production="A02")
        self.assertIn("定妆照隔离", report["errors"][0])
        self.assertEqual(report["counts"], dict(wan=0, h3=0))

    def test_switch_must_not_change_other_shots_even_temporarily(self):
        self.choices()
        self.data["adoptions"][0]["selected"][3] = "b"*32
        save(self.root/"acceptance.json", self.data)
        self.assertIn("其他镜头", audit_production(self.root, self.config)["errors"][0])

    def test_each_intermediate_adoption_must_keep_the_other_shots_and_versions(self):
        self.choices()
        for number, version, field in [(2, 2, "selected"), (2, 1, "model"), (5, 2, "motion"), (5, 1, "board")]:
            with self.subTest(number=number, version=version):
                name = f"adopt-{number}-v{version}.json"
                original = read(self.root/name)
                state = read(self.root/name)
                item = state["origins"][0]["localStorage"][0]
                db = json.loads(item["value"])
                cut = db["list"][0]["shots"][3]["cut"]
                if field == "selected":
                    cut["selected"] = self.data["shots"]["1"]["takes"][0]
                else:
                    cut["takes"][0][field] = "h3"
                item["value"] = json.dumps(db)
                save(self.root/name, state)
                report = audit_production(self.root, self.config)
                save(self.root/name, original)
                self.assertIn(name, report["errors"][0])

    def test_saved_project_must_still_have_both_takes_after_rollback(self):
        self.choices()
        self.remove_comparison_take(self.root/"adopted.json")
        self.assertIn("版本", audit_production(self.root, self.config)["errors"][0])

    @property
    def ratio(self):
        return ("16:9", "9:16", "1:1").index(self.config["ratio"])

    def design(self):
        self.choices()
        def job(key, request):
            uid = request["id"]
            kind = request["kind"]
            folder = self.root/uid
            folder.mkdir()
            extra = {}
            if kind == "motion":
                path = folder/"motion.txt"
                extra["description"] = "起风\n水面波动\n浪花拍岸"
                path.write_text(extra["description"], encoding="utf8")
                worker = dict(phase="draft")
            else:
                path = folder/"result.png"
                size = (640,640) if kind=="character" else [(1024,576),(576,1024),(768,768)][self.ratio]
                Image.new("RGB", size, "teal").save(path)
                stage = dict(pid=9, events=["execution_start","execution_success"], sampling=dict(step=4,total=4))
                worker = dict(pid=9, stages={kind:stage})
            save(folder/"report.json", worker)
            digest = checksum(path)
            save(folder/"job.json", dict(id=uid, kind=kind, status="success", request=request, pid=9,
                                         sha256=digest, seed=77, seconds=12, gpu="test", **extra))
            self.data["attempts"][key] = [dict(id=uid, request=request, status="success",
                                               file=f"{uid}/{path.name}", sha256=digest)]
        character = self.config["character"]
        style = self.config["style"]
        job("character", dict(kind="character", id="c"*32, style=style, character=character, prompt=character))
        for n in self.config["select"]:
            source = self.config["shots"][n-1]
            shot = self.data["shots"][str(n)]
            shot["draft"] = "起风\n水面波动\n浪花拍岸"
            self.config.setdefault("edits", {})[str(n)] = "水面波动"
            req = dict(id=shot["board"], kind="board", character=character, style=style, ratio=self.ratio, cue=source["cue"],
                       prompt=self.config["framing"][n-1]+"，跟随。"+source["prompt"])
            if n in (2,4,5):
                req["reference"] = "c"*32
            if n in (4,5) and 3 in self.config["select"]:
                req["visual"] = self.data["shots"]["3"]["board"]
            job(f"{n}.board", req)
            job(f"{n}.motion", dict(kind="motion", id=f"{20+n:032x}", board=shot["board"], seconds=5))
        save(self.root/"acceptance.json", self.data)

    def test_anime_design_requires_its_own_portrait_and_boards(self):
        self.config["style"] = "anime"
        self.performance()
        report = audit_production(self.root, self.config, production="A02")
        self.assertIn("预检", report["errors"][0])
        self.assertEqual(report["counts"], dict(wan=0, h3=0))
        for key, error in [("character", "定妆照"), ("4.board", "分镜任务")]:
            with self.subTest(key=key):
                item = self.data["attempts"][key][0]
                path = self.root/item["id"]/"job.json"
                original = read(path)
                item["request"]["style"] = "film"
                save(path, dict(original, request=item["request"]))
                save(self.root/"acceptance.json", self.data)
                report = audit_production(self.root, self.config, production="A02")
                self.assertIn(error, report["errors"][0])
                item["request"]["style"] = "anime"
                save(path, original)

    def test_draft_must_match_the_inferred_action_before_editing(self):
        self.design()
        self.data["shots"]["3"]["draft"] = "替代动作"
        save(self.root/"acceptance.json", self.data)
        self.assertIn("草稿", audit_production(self.root, self.config)["errors"][0])

    def test_preflight_is_not_a_successful_image_job(self):
        self.design()
        path = self.root/("c"*32)/"report.json"
        save(path, dict(stages={"character":dict(pid=9, events=[], sampling=dict(step=4,total=4))}))
        self.assertIn("采样", audit_production(self.root, self.config)["errors"][0])

    def performance(self):
        self.design()
        export = self.data["attempts"]["export"][0]
        (self.root/"movie.mp4").write_bytes(b"not an export")
        export.update(id="e"*32, sha256=checksum(self.root/"movie.mp4"), elapsed_s=12)
        for key, items in self.data["attempts"].items():
            if not key.endswith(".video"):
                continue
            for i, item in enumerate(items):
                folder = self.root/item["id"]
                worker = dict(status="checked", model=item["request"]["model"])
                save(folder/"report.json", worker)
                path = folder/"result.mp4"
                path.write_bytes(item["id"].encode())
                item["sha256"] = checksum(path)
                if i:
                    item["reason"] = "comparison"
                save(folder/"job.json", dict(read(folder/"job.json"), sha256=item["sha256"]))
        save(self.root/"acceptance.json", self.data)
        save(self.root/"performance.json", diagnose(self.root, self.data))

    def test_inconsistent_resource_evidence_rejects_the_batch(self):
        self.performance()
        stats = read(self.root/"performance.json")
        next(r for r in stats["tasks"] if r["stage"] == "video")["peak_gpu_mib"] = 0
        save(self.root/"performance.json", stats)
        report = audit_production(self.root, self.config)
        self.assertIn("性能", report["errors"][0])
        self.assertFalse(report["formal_pass"])

    def test_recheck_only_report_cannot_count_as_video(self):
        self.performance()
        report = audit_production(self.root, self.config)
        self.assertEqual(report["status"], "failed")
        self.assertIn("预检", report["errors"][0])
        self.assertEqual(report["counts"], dict(wan=0, h3=0))

    def test_matching_an_unrelated_config_does_not_make_a_formal_project(self):
        for changes in [dict(story="潮来。"), dict(title="临海"), dict(framing=["中景"]*6)]:
            with self.subTest(changes=changes):
                unrelated = dict(self.config, **changes)
                save(self.root/"acceptance.json", dict(self.data, config=unrelated))
                report = audit_production(self.root, unrelated)
                self.assertIn("定稿", report["errors"][0])

    def test_failed_batch_exposes_diagnosis_without_modifying_evidence(self):
        self.performance()
        self.data.update(status="failed", errors=[dict(stage="generate", error="中断")])
        save(self.root/"acceptance.json", self.data)
        save(self.root/"performance.json", diagnose(self.root, self.data))
        before = {p:p.stat().st_mtime_ns for p in self.root.rglob("*")}
        report = audit_production(self.root, self.config)
        self.assertEqual(report["status"], "failed")
        self.assertEqual(report["performance"]["errors"], self.data["errors"])
        self.assertEqual(before, {p:p.stat().st_mtime_ns for p in self.root.rglob("*")})

    def test_worker_sampling_settings_required_before_counting_evidence(self):
        self.performance()
        uid = f"{100:032x}"
        save(self.root/uid/"report.json", dict(status="success", model="wan", settings=dict(steps=20)))
        save(self.root/"performance.json", diagnose(self.root, self.data))
        report = audit_production(self.root, self.config)
        self.assertIn("采样参数", report["errors"][0])
        self.assertEqual(report["counts"], dict(wan=0, h3=0))

    def test_original_board_must_be_the_video_input(self):
        self.queue()
        item = self.data["attempts"]["2.video"][0]
        item["request"]["board"] = self.data["shots"]["3"]["board"]
        path = self.root/item["id"]/"job.json"
        save(path, dict(read(path), request=item["request"]))
        save(self.root/"acceptance.json", self.data)
        self.assertIn("首帧", audit_production(self.root, self.config)["errors"][0])

    def test_unrelated_report_outside_task_folders_does_not_invalidate_performance(self):
        self.performance()
        save(self.root/"other-report.json", {"diagnostics":True})
        report = audit_production(self.root, self.config)
        self.assertIn("预检", report["errors"][0])

    def test_same_story_does_not_accept_a_different_character_or_look(self):
        original = self.config["character"]
        for key in ("姓名", "年龄", "身份", "外貌", "服装"):
            with self.subTest(key=key):
                self.config["character"] = original.replace(self.profile[key], "未知")
                save(self.root/"acceptance.json", self.data)
                self.assertIn("角色", audit_production(self.root, self.config)["errors"][0])

    def test_related_shots_must_describe_the_same_required_prop(self):
        for positions, prop in [([3], self.profile["核心道具"]+"，方形提手"), ([2,3,4], "伞")]:
            with self.subTest(positions=positions):
                for pos in positions:
                    self.config["shots"][pos]["cue"]["prop"] = prop
                save(self.root/"acceptance.json", self.data)
                self.assertIn("道具", audit_production(self.root, self.config)["errors"][0])

    def test_later_boards_must_use_the_object_closeup_as_visual_reference(self):
        self.design()
        for number in (4, 5):
            with self.subTest(number=number):
                item = self.data["attempts"][f"{number}.board"][0]
                path = self.root/item["id"]/"job.json"
                original = read(path)
                item["request"]["visual"] = self.data["shots"]["2"]["board"]
                save(path, dict(original, request=item["request"]))
                save(self.root/"acceptance.json", self.data)
                report = audit_production(self.root, self.config)
                save(path, original)
                item["request"] = original["request"]
                self.assertIn("道具参考", report["errors"][0])
