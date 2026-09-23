"""Conservative lexical hints, not an alternative semantic classifier.

Hints only select empty-output rechecks and normalize explicit fault language.
Unlisted faults can still survive through a source-grounded LLM observation.
"""
import re

from .models import SymptomType


def fault_hint(text: str) -> SymptomType | None:
    patterns = (
        (SymptomType.DATA_LOSS, r"(?:项目|文件|数据|记录).{0,15}(?:丢失|消失|没了|清空)|(?:projects?|files?|data).{0,20}(?:disappeared|deleted|lost|gone)"),
        (SymptomType.EXPOSURE_RISK, r"(?:别人的|其他用户).{0,15}(?:私密|私人|资料)|(?:another user|other users?).{0,20}(?:private|personal)|(?:未经|没有).{0,8}(?:授权|确认).{0,12}(?:执行|命令)"),
        (SymptomType.CRASH, r"闪退|崩溃|(?:启动|打开).{0,10}(?:退出|关闭)|\bcrash(?:es|ing)?\b|\bexits? (?:immediately|on launch)\b"),
        (SymptomType.UNAVAILABLE, r"黑屏|(?:没有|没|无)反应|(?:不|未)生效|不显示|转圈|报.{0,5}错误|\b(?:spins? forever|does nothing|format error)\b|(?:does not|cannot|can't|won't|will not) (?:load|start|open|save|play|display|switch|work|pause|download)\b|shows? no wallpaper|no wallpaper loads"),
        (SymptomType.LAG, r"卡顿|卡死|满载|(?:内存|占用).{0,10}(?:增长|过高)|很高.{0,5}(?:GPU|CPU)|(?:GPU|CPU).{0,12}(?:100|high)|\b(?:lagging|stuttering|memory leak)\b"),
    )
    # Clearly denied/resolved faults must not trigger a lexical rescue.
    if re.search(r"不再|已经修复|已修复|没有.{0,4}(?:闪退|崩溃)|\b(?:no longer|never crashes|does not crash|fixed)\b", text, re.I):
        return None
    for label, pattern in patterns:
        if re.search(pattern, text, re.I):
            return label
    return None
