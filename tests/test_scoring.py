from tablechat.scoring import strict_match, tolerant_match


def test_strict_is_set_equality_like_official():
    assert strict_match([(1, "a"), (2, "b")], [(2, "b"), (1, "a")])  # 不看顺序
    assert strict_match([(1,), (1,)], [(1,)])  # 不看重复次数（官方就是这样）
    assert not strict_match([(1, "a")], [(1, "a", 3)])  # 多一列就不相等
    assert strict_match([(1,)], [(1.0,)])  # Python 里 1 == 1.0


def test_tolerant_fixes_float_tail_only():
    pred, gold = [(0.904907975460123,)], [(0.9049079754601227,)]  # E002 的真实数字
    assert not strict_match(pred, gold)
    assert tolerant_match(pred, gold)
    assert not tolerant_match([(0.9049,)], gold)  # 真正不同的数仍然算错
