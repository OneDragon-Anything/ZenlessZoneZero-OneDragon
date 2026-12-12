"""模板匹配耗时探针。

自动战斗与日常流程里模板匹配是主要 CPU 开销之一，但「一共花了多少、花在哪」
没有现成统计。开启后按调用点、模板尺寸、有无 mask 三个维度累计耗时，定期落盘，
便于对比优化前后的实测差异。

开关默认关闭，设 ``OD_MATCH_PROFILE=1`` 开启。关闭时 ``cv2_utils.match_template``
只多一次布尔判断，不产生任何统计与落盘。

落盘位置 ``.log/match_profile.txt``，每 20 秒或每 500 次调用刷新一次；
进程正常退出时再写一次完整报告。强制结束进程最多丢最后 20 秒样本。
"""
import atexit
import os
import sys
import threading
import time
from collections import defaultdict
from pathlib import Path

_ENV_KEY = 'OD_MATCH_PROFILE'
_DUMP_INTERVAL_SEC = 20.0
_DUMP_EVERY_CALLS = 500
_SAMPLE_CAP = 512  # 每个分组的样本上限，超过就隔点丢弃一半，防止长跑时内存无界增长
_OUTPUT_PATH = Path('.log') / 'match_profile.txt'


def _push_sample(bucket: list[float], value: float) -> None:
    """有界采样：满了就丢掉一半旧样本再追加，保留原有分布形状。"""
    if len(bucket) >= _SAMPLE_CAP:
        del bucket[1::2]
    bucket.append(value)


def _percentile(values: list[float], pct: float) -> float:
    """线性插值取分位数，values 无需预排序。"""
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    pos = (len(ordered) - 1) * pct
    low = int(pos)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (pos - low)


def _fmt_ms(seconds: float) -> str:
    return f'{seconds * 1000:.2f}ms'


class MatchProfiler:
    """模板匹配耗时统计器。线程安全；同一时刻只有一个写者刷新文件。"""

    def __init__(self) -> None:
        # 默认关闭：统计本身有计时与字典累加开销，只在做性能对比时按需开启。
        self.enabled: bool = os.environ.get(_ENV_KEY, '0') != '0'
        self._lock = threading.Lock()
        # 落盘用独立锁：只保护写文件这一步，避免两个线程各自 build 完再交错覆盖
        self._write_lock = threading.Lock()
        self._caller: dict[str, list[float]] = defaultdict(list)
        self._label: dict[str, list[float]] = defaultdict(list)
        self._shape: dict[tuple[int, int, int, int, bool], list[float]] = defaultdict(list)
        self._total_count: int = 0
        self._total_time: float = 0.0
        self._mask_count: int = 0
        self._mask_time: float = 0.0
        self._no_mask_count: int = 0
        self._no_mask_time: float = 0.0
        self._start_at: float = time.time()
        self._last_dump_at: float = time.time()
        self._file_name_cache: dict[str, str] = {}

    def caller_tag(self) -> tuple[str, str]:
        """返回 ``(调用点, 模板标签)``。

        模板标签从调用者栈帧的局部变量推断，因为公共库这一层拿不到模板名：
        优先读 ``template_id``（``TemplateMatcher.match_template`` 的参数），
        其次读 ``template``（``TemplateInfo`` 对象），最后退到 ``state_def``
        （角色状态识别里的状态定义）。都读不到时返回空串，此时只能按调用点归类。

        只能在 ``cv2_utils.match_template`` 里直接调用（依赖固定栈深）；取不到时
        返回占位串，探针不能因为拿不到调用点而影响业务。
        """
        try:
            frame = sys._getframe(2)
        except ValueError:
            return 'unknown', ''
        code = frame.f_code
        name = self._file_name_cache.get(code.co_filename)
        if name is None:
            name = os.path.basename(code.co_filename)
            self._file_name_cache[code.co_filename] = name

        label = ''
        loc = frame.f_locals
        template_id = loc.get('template_id')
        if template_id:
            sub_dir = loc.get('template_sub_dir') or ''
            label = f'{sub_dir}/{template_id}' if sub_dir else str(template_id)
        else:
            tpl = loc.get('template')
            if tpl is not None and hasattr(tpl, 'template_id'):
                sub_dir = getattr(tpl, 'sub_dir', '') or ''
                label = f'{sub_dir}/{tpl.template_id}' if sub_dir else str(tpl.template_id)
            else:
                state_def = loc.get('state_def')
                if state_def is not None:
                    label = f'state_def/{getattr(state_def, "state_name", getattr(state_def, "name", ""))}'
        return f'{name}:{frame.f_lineno}', label

    def record(self, caller: str, label: str, elapsed: float,
               source_w: int, source_h: int, template_w: int, template_h: int,
               has_mask: bool) -> None:
        with self._lock:
            _push_sample(self._caller[caller], elapsed)
            _push_sample(self._label[label or '(未知)'], elapsed)
            _push_sample(self._shape[(source_w, source_h, template_w, template_h, has_mask)], elapsed)
            self._total_count += 1
            self._total_time += elapsed
            if has_mask:
                self._mask_count += 1
                self._mask_time += elapsed
            else:
                self._no_mask_count += 1
                self._no_mask_time += elapsed
            need_dump = (self._total_count % _DUMP_EVERY_CALLS == 0
                         or time.time() - self._last_dump_at >= _DUMP_INTERVAL_SEC)
        if need_dump:
            self._dump()

    def _build_report(self) -> str:
        with self._lock:
            total_count = self._total_count
            total_time = self._total_time
            caller_items = [(k, list(v)) for k, v in self._caller.items()]
            label_items = [(k, list(v)) for k, v in self._label.items()]
            shape_items = [(k, list(v)) for k, v in self._shape.items()]
            mask_count, mask_time = self._mask_count, self._mask_time
            nomask_count, nomask_time = self._no_mask_count, self._no_mask_time
            elapsed = time.time() - self._start_at

        all_times = [t for _, v in caller_items for t in v]
        lines: list[str] = []
        lines.append('# 模板匹配耗时探针')
        lines.append(f'# 采样时长 {elapsed:.1f}s  结束于 {time.strftime("%Y-%m-%d %H:%M:%S")}')
        lines.append('')
        lines.append('## 总览')
        if total_count == 0:
            lines.append('无样本')
            return '\n'.join(lines)
        lines.append(f'调用 {total_count} 次  总耗时 {total_time:.3f}s  '
                     f'均值 {_fmt_ms(total_time / total_count)}  '
                     f'P50 {_fmt_ms(_percentile(all_times, 0.50))}  '
                     f'P95 {_fmt_ms(_percentile(all_times, 0.95))}  '
                     f'P99 {_fmt_ms(_percentile(all_times, 0.99))}  '
                     f'最大 {_fmt_ms(max(all_times))}')
        if total_time > 0:
            lines.append(f'带 mask  {mask_count:6d} 次  {mask_time:7.3f}s  '
                         f'占 {mask_time / total_time * 100:5.1f}%  均值 {_fmt_ms(mask_time / mask_count) if mask_count else "-"}')
            lines.append(f'无 mask  {nomask_count:6d} 次  {nomask_time:7.3f}s  '
                         f'占 {nomask_time / total_time * 100:5.1f}%  均值 {_fmt_ms(nomask_time / nomask_count) if nomask_count else "-"}')
        lines.append('')

        lines.append('## 按调用点（总耗时降序，Top 25）')
        lines.append(f'{"次数":>7} {"总耗时":>10} {"均值":>9} {"P95":>9} {"最大":>9}  调用点')
        caller_items.sort(key=lambda kv: sum(kv[1]), reverse=True)
        for key, values in caller_items[:25]:
            total = sum(values)
            lines.append(f'{len(values):>7} {total:>9.3f}s {_fmt_ms(total / len(values)):>9} '
                         f'{_fmt_ms(_percentile(values, 0.95)):>9} {_fmt_ms(max(values)):>9}  {key}')
        lines.append('')

        lines.append('## 按模板（总耗时降序，Top 30）')
        lines.append(f'{"次数":>7} {"总耗时":>10} {"均值":>9} {"P95":>9}  模板')
        label_items.sort(key=lambda kv: sum(kv[1]), reverse=True)
        for key, values in label_items[:30]:
            total = sum(values)
            lines.append(f'{len(values):>7} {total:>9.3f}s {_fmt_ms(total / len(values)):>9} '
                         f'{_fmt_ms(_percentile(values, 0.95)):>9}  {key}')
        lines.append('')

        lines.append('## 按尺寸组合（总耗时降序，Top 15）  来源->模板 mask')
        lines.append(f'{"次数":>7} {"总耗时":>10} {"均值":>9}  尺寸')
        shape_items.sort(key=lambda kv: sum(kv[1]), reverse=True)
        for key, values in shape_items[:15]:
            total = sum(values)
            sw, sh, tw, th, has_mask = key
            lines.append(f'{len(values):>7} {total:>9.3f}s {_fmt_ms(total / len(values)):>9}  '
                         f'{sw}x{sh} -> {tw}x{th}  mask={has_mask}')
        return '\n'.join(lines)

    def _dump(self) -> None:
        with self._lock:
            if self._total_count == 0:
                # 一个样本都没有就不落盘，否则会用空报告盖掉上一次的有效数据
                return
        report = self._build_report()
        with self._write_lock:
            try:
                _OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
                _OUTPUT_PATH.write_text(report, encoding='utf-8')
                with self._lock:
                    self._last_dump_at = time.time()
            except OSError:
                # 探针自身失败不应影响业务；交给 atexit 再试一次
                pass

    def dump(self) -> None:
        """立即写一次报告。"""
        self._dump()

    def report(self) -> str:
        return self._build_report()


profiler = MatchProfiler()
if profiler.enabled:
    # 关闭时连退出钩子都不挂，避免进程结束时写空报告覆盖上一次的有效数据
    atexit.register(profiler.dump)
