import unittest
from src.answer_checks import (check_length, check_data, check_numbers,
                               run_all)

CTX = {
    "now": {"lap_last": 83.512, "laps_remain": 5, "fuel_level": 18.4,
            "position": 4, "relative_humidity": 0.62},
    "derived": {"laps_of_fuel": 6.2, "delta_to_best": 0.4, "laps_spare": 1.2},
}


class LengthTests(unittest.TestCase):
    def test_short_answer_passes(self):
        self.assertIsNone(check_length("油够跑六圈", 60))

    def test_over_limit_fails(self):
        self.assertIsNotNone(check_length("字" * 61, 60))

    def test_exactly_at_limit_passes(self):
        self.assertIsNone(check_length("字" * 60, 60))

    def test_empty_answer_passes(self):
        self.assertIsNone(check_length("", 60))


class DataTests(unittest.TestCase):
    def test_known_fields_pass(self):
        self.assertIsNone(check_data(["laps_of_fuel"], CTX))

    def test_invented_field_fails(self):
        self.assertIsNotNone(check_data(["fuel_pressure"], CTX))

    def test_empty_list_passes(self):
        self.assertIsNone(check_data([], CTX))

    def test_non_list_fails(self):
        self.assertIsNotNone(check_data("laps_of_fuel", CTX))


class NumberTests(unittest.TestCase):
    def test_exact_number_passes(self):
        self.assertIsNone(check_numbers("油还够跑 6.2 圈", CTX, "油还够吗"))

    def test_invented_number_fails(self):
        self.assertIsNotNone(check_numbers("油还够跑 9.9 圈", CTX, "油还够吗"))

    def test_chinese_numerals_are_rejected(self):
        self.assertIsNotNone(check_numbers("油还够跑六圈", CTX, "油还够吗"))

    def test_laptime_minutes_seconds_is_allowed(self):
        # 84.512 = 1 分 24.5 秒，与 lap_last 83.512 差 1 秒内
        self.assertIsNone(check_numbers("上一圈 1 分 24 秒", CTX, "上圈多少"))

    def test_percentage_scaling_is_allowed(self):
        self.assertIsNone(check_numbers("湿度 62%", CTX, "湿度多少"))

    def test_percentage_without_source_fails(self):
        self.assertIsNotNone(check_numbers("湿度 91%", CTX, "湿度多少"))

    def test_ordinal_matches_position(self):
        self.assertIsNone(check_numbers("现在第 4 名", CTX, "第几名"))

    def test_ordinal_mismatch_fails(self):
        self.assertIsNotNone(check_numbers("现在第 2 名", CTX, "第几名"))

    def test_number_from_question_is_exempt(self):
        self.assertIsNone(check_numbers("确实慢了 0.3 秒", CTX, "为什么慢了0.3秒"))

    def test_answer_without_numbers_passes(self):
        self.assertIsNone(check_numbers("雨要来了，注意轮胎", CTX, "天气"))

    def test_integer_rounding_is_rejected(self):
        # 6.2 → 「6 圈」差 0.2，超过 0.05 容差，必须拒绝
        self.assertIsNotNone(check_numbers("油还够跑 6 圈", CTX, "油还够吗"))

    def test_laps_spare_passes(self):
        self.assertIsNone(check_numbers("还多 1.2 圈", CTX, "油"))

    def test_delta_passes(self):
        self.assertIsNone(check_numbers("比最佳慢 0.4 秒", CTX, "圈速"))


class RunAllTests(unittest.TestCase):
    def test_all_pass_returns_true(self):
        ok, checks = run_all({"answer": "油还够跑 6.2 圈", "data_used": ["laps_of_fuel"]},
                             CTX, "油还够吗", 60)
        self.assertTrue(ok)
        self.assertEqual(checks, {"length": "pass", "data": "pass", "number": "pass"})

    def test_one_fail_returns_false(self):
        ok, checks = run_all({"answer": "油还够跑 9.9 圈", "data_used": ["laps_of_fuel"]},
                             CTX, "油还够吗", 60)
        self.assertFalse(ok)
        self.assertEqual(checks["number"], "fail")
        self.assertEqual(checks["length"], "pass")

    def test_reasons_are_reported(self):
        ok, checks = run_all({"answer": "字" * 100, "data_used": ["bogus"]},
                             CTX, "油", 60)
        self.assertFalse(ok)
        self.assertIn("reasons", checks)

    def test_missing_keys_do_not_raise(self):
        ok, checks = run_all({}, CTX, "油", 60)
        self.assertTrue(ok)      # 空回答没有数字、没有字段，三道闸都过


class DataAliasTests(unittest.TestCase):
    """data_used 的常见别名不能整条杀掉回答（v1.5.2 问题 #7）。

    实测：回答与数字都对，只因为 data_used 写了 `lap_time` 就被判失败。
    别名解析成白名单字段后仍走原来的「白名单 + 本次上下文存在」两道检查，
    数值校验完全不经过这里；真未知字段照样拒绝。
    """

    CTX = {"now": {"lap_last": 83.512, "lap_best": 83.104, "laps_remain": 5},
           "derived": {"avg3": 83.4}}

    def test_lap_time_alias_passes(self):
        self.assertIsNone(check_data(["lap_time"], self.CTX))

    def test_last_lap_alias_passes(self):
        self.assertIsNone(check_data(["last_lap"], self.CTX))

    def test_best_lap_alias_passes(self):
        self.assertIsNone(check_data(["best_lap"], self.CTX))

    def test_dotted_alias_passes(self):
        self.assertIsNone(check_data(["now.lap_time"], self.CTX))

    def test_alias_keeps_other_entries_checked(self):
        # 别名本身合法，但同一个列表里的未知字段仍然要拒绝
        self.assertIsNotNone(check_data(["lap_time", "fuel_pressure"], self.CTX))

    def test_unknown_field_still_rejected(self):
        for name in ("engine_temp", "lap_average", "lap_best_time"):
            with self.subTest(field=name):
                self.assertIsNotNone(check_data([name], self.CTX))

    def test_alias_rejected_when_target_absent_from_this_context(self):
        # 本轮上下文没有 lap_last 时，别名也不能凭空成立
        ctx = {"now": {"laps_remain": 5}, "derived": {"laps_spare": 1.2}}
        self.assertIsNotNone(check_data(["lap_time"], ctx))

    def test_alias_does_not_bypass_number_gate(self):
        payload = {"answer": "上一圈 1分23.5秒", "data_used": ["lap_time"]}
        ok, checks = run_all(payload, self.CTX, "上一圈多少", 60)
        self.assertTrue(ok, checks)
        # 数值仍然要能对上：换一个编造的分秒，data 闸过、number 闸必须拦
        payload = {"answer": "上一圈 1分30.0秒", "data_used": ["lap_time"]}
        ok, checks = run_all(payload, self.CTX, "上一圈多少", 60)
        self.assertFalse(ok)
        self.assertEqual(checks["data"], "pass")
        self.assertEqual(checks["number"], "fail")


SEGMENT_CTX = {
    "now": {"lap_last": 83.512, "laps_remain": 5},
    "derived": {"delta_to_best": 0.4},
    "segments": {
        "count": 4,
        "player": [{"lap": 12, "lap_time": 102.5,
                    "lap_time_spoken": "1分42.5秒",
                    "sectors": [25.4, 24.9, 30.0, 22.2]}],
        "target": {"role": "ahead", "car_idx": 2,
                   "sectors": [25.0, 24.7, 30.4, 21.9],
                   "deltas": [-0.4, -0.2, 0.4, -0.3],
                   "deltas_spoken": ["慢0.40秒", "慢0.20秒",
                                     "快0.40秒", "慢0.30秒"]},
        "best_loss": [{"sector": 1, "delta_s": 0.4,
                       "delta_spoken": "0.40秒"},
                      {"sector": 4, "delta_s": 0.3,
                       "delta_spoken": "0.30秒"}],
    },
}


class SegmentDataTests(unittest.TestCase):
    """data_used 里的 segments.* 必须真实存在于本次上下文。"""

    def test_layer_and_paths_pass(self):
        for name in ("segments", "segments.target", "segments.target.deltas",
                     "segments.target.deltas_spoken", "segments.player",
                     "segments.best_loss", "segments.count"):
            with self.subTest(name=name):
                self.assertIsNone(check_data([name], SEGMENT_CTX), name)

    def test_unknown_segments_field_is_rejected(self):
        self.assertIsNotNone(check_data(["segments.target.tyre"], SEGMENT_CTX))

    def test_segments_absent_from_context_is_rejected(self):
        self.assertIsNotNone(check_data(["segments"], CTX))

    def test_segment_leaf_names_are_whitelisted(self):
        from src.race_context import ALLOWED_FIELDS
        for name in ("segments", "count", "player", "target", "best_loss",
                     "role", "car_idx", "sectors", "deltas", "deltas_spoken",
                     "sector", "delta_s", "delta_spoken", "lap_time",
                     "lap_time_spoken"):
            with self.subTest(name=name):
                self.assertIn(name, ALLOWED_FIELDS)


class SegmentNumberTests(unittest.TestCase):
    """answer_checks.check_numbers：段号按 count、段差按 |delta| + 方向。"""

    def check(self, answer, question="哪一段慢"):
        return check_numbers(answer, SEGMENT_CTX, question)

    def test_sector_ordinal_within_count_passes(self):
        self.assertIsNone(self.check("第 3 段比较慢"))

    def test_sector_ordinal_out_of_range_fails(self):
        self.assertIsNotNone(self.check("第 7 段比较慢"))

    def test_sector_ordinal_without_segments_layer_fails(self):
        self.assertIsNotNone(check_numbers("第 3 段比较慢", CTX, "哪一段慢"))

    def test_sector_loss_matches_signed_delta(self):
        # 第 2 段 delta = -0.2 → 我慢 0.20 秒
        self.assertIsNone(self.check("第 2 段比前车慢 0.20 秒"))

    def test_sector_loss_invented_value_fails(self):
        self.assertIsNotNone(self.check("第 2 段比前车慢 0.35 秒"))

    def test_sector_loss_wrong_direction_fails(self):
        # 该段实际落后，却说「快」
        self.assertIsNotNone(self.check("第 2 段比前车快 0.20 秒"))

    def test_sector_loss_direction_matches_positive_delta(self):
        # 第 3 段 delta = +0.4 → 对方更慢，我快了 0.4 秒
        self.assertIsNone(self.check("第 3 段比前车快 0.40 秒"))

    def test_sector_time_still_uses_normal_number_gate(self):
        self.assertIsNone(self.check("第 2 段用了 24.9 秒"))
        self.assertIsNotNone(self.check("第 2 段用了 24.1 秒"))

    def test_chinese_sector_ordinal_is_allowed(self):
        # 「第二段」的「二」是序数，不是可播报数值；段号仍按 count 校验。
        self.assertIsNone(self.check("第二段比前车慢 0.20 秒"))
        self.assertIsNotNone(self.check("第八段比前车慢 0.20 秒"))

    def test_chinese_numerals_outside_segments_still_rejected(self):
        self.assertIsNotNone(self.check("第 2 段比前车慢了零点二秒"))

    def test_other_numbers_are_still_checked(self):
        self.assertIsNotNone(self.check("第 2 段比前车慢 0.20 秒，还剩 9 圈"))


if __name__ == '__main__':
    unittest.main()


class DottedPathTests(unittest.TestCase):
    """嵌套数据用点路径引用是合法的，但路径本身必须真实存在。"""

    NESTED = {
        "now": {"position": 4, "laps_remain": 5},
        "derived": {"laps_of_fuel": 6.2},
        "opponents": {"leader": {"pos": 1, "best_lap": 82.1},
                      "ahead": {"gap_s": 1.8}},
    }

    def test_valid_dotted_path_passes(self):
        self.assertIsNone(check_data(["opponents.leader.best_lap"], self.NESTED))

    def test_valid_two_level_path_passes(self):
        self.assertIsNone(check_data(["opponents.ahead.gap_s"], self.NESTED))

    def test_missing_intermediate_rejected(self):
        self.assertIsNotNone(check_data(["opponents.behind.gap_s"], self.NESTED))

    def test_missing_leaf_rejected(self):
        self.assertIsNotNone(check_data(["opponents.leader.tyre_temp"], self.NESTED))

    def test_leaf_outside_whitelist_rejected(self):
        # 路径存在但末段字段不在白名单——防的是「顺着结构编一个新字段名」
        nested = {"opponents": {"leader": {"fabricated": 1}}}
        self.assertIsNotNone(check_data(["opponents.leader.fabricated"], nested))

    def test_flat_names_still_work(self):
        self.assertIsNone(check_data(["laps_of_fuel", "position"], self.NESTED))

    def test_abbreviated_path_without_layer_prefix_passes(self):
        # 模型常省略层名：leader.best_lap 等价于 opponents.leader.best_lap
        self.assertIsNone(check_data(["leader.best_lap"], self.NESTED))

    def test_bare_leaf_name_passes(self):
        self.assertIsNone(check_data(["best_lap"], self.NESTED))

    def test_abbreviated_path_to_missing_node_still_rejected(self):
        self.assertIsNotNone(check_data(["behind.gap_s"], self.NESTED))


class ChineseMeasureWordTests(unittest.TestCase):
    """中文数字做量词时不是数值，不能误杀。

    实测：三条真实回答（前车圈速 / 圈速稳定吗 / 有没有进步）里明明只有
    阿拉伯数字，却因为「最近一圈」的「一」被判成中文数字表述。
    """

    CTX = {"now": {"lap_last": 83.512, "lap_best": 83.104},
           "derived": {"delta_to_best": 0.4}}

    def test_zuijin_yiquan_is_measure_word(self):
        self.assertIsNone(check_numbers(
            "稳定，最近一圈83.512，最佳83.104，差0.4。", self.CTX, "圈速稳定吗"))

    def test_zhe_yiquan_is_measure_word(self):
        self.assertIsNone(check_numbers(
            "这一圈83.512，比最佳慢0.4。", self.CTX, ""))

    def test_quantity_claim_still_rejected(self):
        # 「还剩一圈」是在陈述数量，不是量词——必须继续拦
        self.assertIsNotNone(check_numbers("还剩一圈", self.CTX, ""))

    def test_chinese_quantity_still_rejected(self):
        self.assertIsNotNone(check_numbers("油还够跑六圈", self.CTX, ""))


def test_release_replay_rejects_unsupported_race_conclusions():
    from src.answer_checks import check_race_conclusions

    ctx = {"now": {"gap_ahead_s": 3.1, "gap_behind_s": 2.69}, "derived": {}}
    question = "按前后距离，最要留意哪台车？"
    assert check_race_conclusions("先盯前车，差3.1秒，后车2.69秒更近。", ctx, question)
    assert check_race_conclusions("后车更近，差2.69秒，前车差3.1秒。", ctx, question) is None
    assert check_race_conclusions("3档119，水温82.7，车况正常。", ctx, "")
    assert check_race_conclusions("油量40.8，每圈3.75，够跑10.9圈。", ctx, "") is None
    assert check_race_conclusions("油量40.8，油够用。", ctx, "")
    ctx["derived"]["laps_spare"] = 3
    assert check_race_conclusions("油量40.8，油够用。", ctx, "") is None


def test_pronoun_two_referents_does_not_disable_numerical_validation():
    ctx = {"now": {"lap_last": 142.978, "lap_best": 142.978}}
    assert check_numbers("上一圈2分23.0秒，最快圈也是2分23.0秒，两者一样。", ctx, "") is None
    assert check_numbers("两者一样，都是两圈。", ctx, "") is not None
    assert check_numbers("两者一样，上一圈是2分24.0秒。", ctx, "") is not None


def test_race_conclusions_respect_scope_of_questions_conditions_and_uncertainty():
    from src.answer_checks import check_race_conclusions

    ctx = {"now": {}, "derived": {}}
    for honest in (
        "缺少剩余圈数，无法判断油量够用。",
        "无法确认车况正常。",
        "不能确认现在的发动机正常。",
        "不能推断这辆车车况正常。",
        "没有证据能说明车况正常。",
        "不是说车况正常。",
        "不确定车况没问题。",
        "油量可能够用。",
        "如果油量够用，车况正常时可以继续观察。",
        "若车况正常，可继续观察。",
        "车况正常与否，目前无法判断。",
        "目前油量够用，还是得再确认？",
        "车况正常吗",
    ):
        assert check_race_conclusions(honest, ctx, "") is None, honest
    for asserted in (
        "剩余圈数读不到，但油量肯定够用。",
        "没看到数据，不过车况没问题。",
        "无法判断油量够用；但整车正常。",
        "车况正常！",
        "当前油量足够完赛。",
    ):
        assert check_race_conclusions(asserted, ctx, "") is not None, asserted


def test_fuel_range_finish_and_position_are_independent_claims():
    ctx = {"now": {"fuel_level": 4, "fuel_per_lap": 2, "laps_of_fuel": 2,
                   "laps_remain": 8, "position": 5, "class_position": 2},
           "derived": {"laps_spare": -6}, "session": {"total_laps": 19}}
    question = "油还够完赛吗，还能跑几圈，我排第几？"
    for answer in (
        "油量够完赛。", "油还够跑8圈。", "你排第5名，还剩5升油。", "你排第一名。",
        "够，当前油量4升。", "你还有4升油，足够完赛。", "油量可以跑到终点。",
        "油量足够。", "约8圈。", "目前4升，能跑8圈。", "你总排第2。",
        "你排2名。", "P2。", "还剩2升油。", "油量4L，续航4圈。", "油耗4升。",
    ):
        assert not run_all({"answer": answer}, ctx, question, 90)[0], answer
    for answer in (
        "你排第5名，还剩4升油。", "你在本组第2名。", "你在组别中排第2位。",
        "P5，比赛剩8圈，油够跑2圈，还差6圈。", "油量足够跑完2圈。",
        "油不够完赛。", "还剩4升油，每圈2升。", "比赛全程19圈。", "不够，续航2圈。",
    ):
        assert run_all({"answer": answer}, ctx, question, 90)[0], answer
    ctx["derived"]["laps_spare"] = 1
    ctx["now"]["laps_of_fuel"] = 9
    assert not run_all({"answer": "油量不够完赛。"}, ctx, question, 90)[0]
    assert run_all({"answer": "油量够完赛。"}, ctx, question, 90)[0]
