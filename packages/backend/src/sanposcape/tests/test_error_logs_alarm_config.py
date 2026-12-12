"""template.yaml の ERROR ログのアラーム（SS-287。infra の ADR-0006）の整合を検証する。

3 関数のロググループに置いたメトリクスフィルタが、アプリの JSON ログ（`JsonLogFormatter`）の
`level` の値と一致していないと、ERROR を出しても黙って鳴らない（欠損は正常扱い）。フィルタが
数えるメトリクスとアラームが見るメトリクスがずれても同じ。ここではその 2 つと、全関数が対象に
入っていることを固定する。名前の接頭辞と通知先は test_monitoring_config.py が見る。
"""

import json
import logging
import re

import pytest

from sanposcape.core.logs import JsonLogFormatter
from sanposcape.tests.template_loader import load_resources

_FILTER_TYPE = "AWS::Logs::MetricFilter"
_LOG_GROUP_TYPE = "AWS::Logs::LogGroup"
_FUNCTION_TYPE = "AWS::Serverless::Function"
_ALARM_LOGICAL_ID = "ErrorLogsAlarm"
# フィルタパターンの `$.level = "X"` の X を拾う。
_LEVEL_IN_PATTERN = re.compile(r'\$\.level\s*=\s*"([A-Z]+)"')


def _of_type(resource_type: str) -> dict[str, dict]:
    return {
        logical_id: resource
        for logical_id, resource in load_resources().items()
        if resource["Type"] == resource_type
    }


def _filters() -> dict[str, dict]:
    return {logical_id: r["Properties"] for logical_id, r in _of_type(_FILTER_TYPE).items()}


def _formatted_level(level: int) -> str:
    record = logging.LogRecord("sanposcape.test", level, __file__, 1, "message", None, None)
    return json.loads(JsonLogFormatter().format(record))["level"]


def test_every_function_log_group_has_an_error_logs_filter() -> None:
    """関数ごとのロググループ（`/aws/lambda/<関数名>`）のすべてにフィルタが 1 つずつあること。

    関数を足したときにフィルタを足し忘れると、その関数の ERROR だけ鳴らなくなるため。
    """
    resources = load_resources()
    function_names = {
        resources[logical_id]["Properties"]["FunctionName"]
        for logical_id in _of_type(_FUNCTION_TYPE)
    }
    log_groups = {
        logical_id: r["Properties"]["LogGroupName"]
        for logical_id, r in _of_type(_LOG_GROUP_TYPE).items()
    }
    filtered = [properties["LogGroupName"] for properties in _filters().values()]

    assert {log_groups[logical_id] for logical_id in filtered} == {
        f"/aws/lambda/{name}" for name in function_names
    }
    assert len(filtered) == len(set(filtered))


@pytest.mark.parametrize("logical_id", sorted(_filters()))
def test_filter_matches_the_levels_the_json_formatter_writes(logical_id: str) -> None:
    """パターンが見る level の値が、JsonLogFormatter が ERROR / CRITICAL に書く値と同じこと。"""
    pattern = _filters()[logical_id]["FilterPattern"]

    assert set(_LEVEL_IN_PATTERN.findall(pattern)) == {
        _formatted_level(logging.ERROR),
        _formatted_level(logging.CRITICAL),
    }
    assert "WARNING" not in pattern


@pytest.mark.parametrize("logical_id", sorted(_filters()))
def test_filter_counts_into_the_metric_the_alarm_watches(logical_id: str) -> None:
    """どのフィルタも 1 件につき 1 を、アラームと同じ名前空間・メトリクス（次元なし）に足すこと。"""
    alarm = load_resources()[_ALARM_LOGICAL_ID]["Properties"]
    (transformation,) = _filters()[logical_id]["MetricTransformations"]

    assert transformation["MetricNamespace"] == alarm["Namespace"]
    assert transformation["MetricName"] == alarm["MetricName"]
    assert transformation["MetricValue"] == "1"
    assert "Dimensions" not in transformation
    assert "Dimensions" not in alarm


def test_alarm_fires_on_a_single_error_log_in_five_minutes() -> None:
    """5 分間に 1 件で鳴り、データが無い（ERROR が出ていない）ときは正常扱いであること。"""
    alarm = load_resources()[_ALARM_LOGICAL_ID]["Properties"]

    assert alarm["Statistic"] == "Sum"
    assert alarm["Period"] == 300
    assert alarm["Threshold"] == 1
    assert alarm["ComparisonOperator"] == "GreaterThanOrEqualToThreshold"
    assert alarm["TreatMissingData"] == "notBreaching"
