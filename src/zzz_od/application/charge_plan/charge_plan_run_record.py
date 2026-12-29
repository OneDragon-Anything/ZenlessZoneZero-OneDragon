import hashlib
import json
import os
import tempfile
import time
from contextlib import suppress
from pathlib import Path

import yaml

from one_dragon.base.config.yaml_operator import invalidate_cache
from one_dragon.base.operation.application_run_record import AppRunRecord
from one_dragon.utils import yaml_utils
from one_dragon.utils.log_utils import log
from zzz_od.application.charge_plan.charge_plan_config import ChargePlanConfig
from zzz_od.application.charge_plan.daily_charge import DailyCharge, Resources


class ChargePlanRunRecord(AppRunRecord):
    MAX_CHARGE_POWER = 240
    _DAILY_KEYS = ('daily_restore', 'daily_deploy', 'daily_charge_done_dt')

    def __init__(self, instance_idx: int | None = None, game_refresh_hour_offset: int = 0):
        AppRunRecord.__init__(
            self,
            'charge_plan',
            instance_idx=instance_idx,
            game_refresh_hour_offset=game_refresh_hour_offset
        )
        self.daily_charge: DailyCharge | None = None
        self.daily_left: int = 0
        self.daily_dt: str = ''
        self.challenge_config: ChargePlanConfig | None = None
        self.daily_challenge: bool = False
        self.daily_cost: int = 0
        self.daily_resources: Resources | None = None
        if not self.get('daily_digest') and any(self.get(key) is not None for key in self._DAILY_KEYS):
            # 旧版没有摘要，先以原始单据为本次写入的基准。
            self.refresh_daily()

    @staticmethod
    def _is_day(value: object) -> bool:
        return isinstance(value, str) and len(value) == 8 and value.isdigit()

    @classmethod
    def _valid_receipt(cls, value: dict, *, deploy: bool) -> bool:
        if value == {}:
            return True  # 明确未发出的操作允许撤销
        if (not isinstance(value, dict) or not cls._is_day(value.get('dt'))
                or ('settled' in value and not isinstance(value['settled'], bool))
                or type(value.get('left')) is not int or not 0 < value['left'] <= 60):
            return False
        if deploy:
            if type(value.get('max_left')) is not int or not 0 <= value['max_left'] < value['left']:
                return False
        elif value.get('settled') is True:
            return 'expected' not in value
        expected = value.get('expected')
        return (isinstance(expected, list) and len(expected) == 3
                and all(type(n) is int and n >= 0 for n in expected))

    def _daily_digest(self, data: dict) -> str:
        # 只核对本实例的日常单据，普通运行状态变化不影响结算。
        receipts = {key: data[key] for key in self._DAILY_KEYS if key in data}
        return hashlib.sha256(json.dumps([self.instance_idx, receipts], sort_keys=True).encode()).hexdigest()

    def _read_record(self) -> dict | None:
        """绕过配置缓存。已有文件读取失败、残缺时，不能用空值覆盖它。"""
        if not self.file_path:
            return None
        try:
            with open(self.file_path, 'rb') as file:
                raw = file.read()
                if len(raw) != os.fstat(file.fileno()).st_size:
                    return None
            data = yaml_utils.safe_load(raw)
            if (not isinstance(data, dict)
                    or ('daily_charge_done_dt' in data and not self._is_day(data['daily_charge_done_dt']))
                    or not self._valid_receipt(data.get('daily_restore', {}), deploy=False)
                    or not self._valid_receipt(data.get('daily_deploy', {}), deploy=True)):
                return None
            if 'daily_digest' in data:
                if data['daily_digest'] != self._daily_digest(data):
                    return None
            elif any(key in data for key in self._DAILY_KEYS):
                # 旧版未带摘要。原样读入，下次保存时升级。
                data['daily_digest'] = self._daily_digest(data)
            elif self.get('daily_digest'):
                return None
            return data
        except FileNotFoundError:
            return None if self.get('daily_digest') or self.is_file_exists else {}
        except (OSError, ValueError, TypeError, yaml.YAMLError):
            return None

    def refresh_daily(self) -> bool:
        data = self._read_record()
        if data is None:
            return False
        self.data = data
        return True

    @property
    def daily_receipt(self) -> str | None:
        return self.get('daily_digest')

    def daily_receipt_current(self, expected: str | None = None) -> bool:
        data = self._read_record()
        return (data is not None and data.get('daily_digest') == self.daily_receipt
                and (expected is None or expected == self.daily_receipt))

    def save(self) -> None:
        self._save_record()

    def update(self, key: str, value, save: bool = True) -> None:
        if save and key in self._DAILY_KEYS:
            self._save_record(key, value)
        else:
            super().update(key, value, save)

    def _save_record(self, key: str | None = None, value=None) -> bool:
        # 框架在应用启动时先重置普通状态，不能把首次读取失败当作空白实例。
        old = self._read_record()
        if old is None or not isinstance(self.data, dict):
            return False
        if key and old.get('daily_digest') != self.get('daily_digest'):
            self.data = old
            return False
        # 启动时缓存可能只读到半份文件。以本次完整读回的单据为准，只替换明确更新的一项。
        ordinary = {k: v for k, v in self.data.items() if k not in self._DAILY_KEYS and k != 'daily_digest'}
        self.data = {**old, **ordinary}
        if key:
            self.data[key] = value
        if not any(k in self.data for k in self._DAILY_KEYS):
            super().save()
            return True
        temp = None
        try:
            write_path = self._get_write_path()
            if not write_path or not self._ensure_write_path_ready():
                self.data = old
                return False
            path = Path(write_path)
            # 摘要放首行。即使文件截断后仍是有效 YAML 也不能漏掉尾部未结算的单据。
            signed = {'daily_digest': self._daily_digest(self.data)}
            signed.update((k, v) for k, v in self.data.items() if k != 'daily_digest')
            with tempfile.NamedTemporaryFile('w', dir=path.parent, encoding='utf-8', delete=False) as file:
                temp = Path(file.name)
                yaml.safe_dump(signed, file, allow_unicode=True, sort_keys=False)
                file.flush()
                os.fsync(file.fileno())
            # 写临时文件期间若单据已被替换，不能用旧状态覆盖。
            if self._read_record() != old:
                self.data = old
                return False
            os.replace(temp, path)
            temp = None
            self.file_path = str(path)
            invalidate_cache(self.file_path)
            self.data = signed
            return True
        except (OSError, ValueError, TypeError, yaml.YAMLError):
            self.data = old
            log.warning('未能保存日常消耗记录，暂停本次消耗', exc_info=True)
            return False
        finally:
            if temp is not None:
                with suppress(OSError):
                    temp.unlink(missing_ok=True)

    def _commit_daily(self, key: str, receipt: dict) -> bool:
        return self._save_record(key, receipt) and self.refresh_daily() and self.get(key) == receipt

    def accepts_daily_progress(self, left: int) -> bool:
        """出战前写入本场结算后的剩余目标上限，重启后仍须等到进度更新。"""
        if not self.refresh_daily() or (left > 0 and self.get('daily_charge_done_dt') == self.daily_dt):
            return False
        last = self.get('daily_deploy', {})
        return last.get('dt') != self.daily_dt or left <= last.get('max_left', 0)

    @staticmethod
    def _resources_match(expected: list[int] | None, actual: Resources) -> bool:
        return bool(expected and len(expected) == 3 and tuple(expected[1:]) == actual[1:]
                    and actual[0] in (expected[0], expected[0] + 1))

    def begin_daily_deploy(self) -> bool:
        if not self.accepts_daily_progress(self.daily_left):
            return False
        charge, reserve, batteries = self.daily_resources
        previous = self.get('daily_deploy', {})
        current = {
            'dt': self.daily_dt, 'left': self.daily_left, 'max_left': max(0, self.daily_left - self.daily_cost),
            'expected': [charge - self.daily_cost, reserve, batteries],
        }
        # 新日仍可使用现有电量，但不能用新一场覆盖未核实的旧消耗。
        if previous.get('unresolved') or (previous and not previous.get('settled')):
            current['unresolved'] = previous.get('unresolved', previous)
        return self._commit_daily('daily_deploy', current)

    def verify_daily_deploy(
        self, resources: Resources, *, task_left: int | None = None, receipt: str | None = None,
    ) -> None:
        if task_left is not None:
            if not receipt or not self.refresh_daily() or self.daily_receipt != receipt:
                return
        elif not self.daily_left or not self.accepts_daily_progress(self.daily_left):
            return
        previous = self.get('daily_deploy', {})
        if task_left is not None and (previous.get('dt') != self.daily_dt or previous.get('max_left') != task_left):
            return
        if (previous and not previous.get('settled') and self.daily_dt == self.get_current_dt()
                and self._resources_match(previous.get('expected'), resources)):
            self.update('daily_deploy', {**previous, 'settled': True})

    def can_plan_daily_charge(self, instance_idx: int) -> bool:
        """同一账号同一日常进度只能确认一次。等待核对上次消耗时不再补电。"""
        if not self.accepts_daily_progress(self.daily_left):
            return False
        previous = self.get('daily_restore', {})
        deploy = self.get('daily_deploy', {})
        return (
            instance_idx == self.instance_idx and self.daily_dt == self.get_current_dt()
            and 0 < self.daily_left <= 60
            and (not deploy or (deploy.get('settled') is True and not deploy.get('unresolved')))
            and 'expected' not in previous
            and (previous.get('dt') != self.daily_dt or self.daily_left < previous.get('left', 0))
        )

    def begin_daily_restore(self, instance_idx: int) -> bool:
        """先保存本次预期变化，防止确认后中断导致重复消耗。"""
        if self.daily_charge is None or not self.can_plan_daily_charge(instance_idx):
            return False
        return self._commit_daily('daily_restore', {
            'dt': self.daily_dt, 'left': self.daily_left, 'expected': list(self.daily_charge.after),
        })

    def verify_daily_restore(self, resources: Resources) -> bool:
        if self.daily_dt != self.get_current_dt() or not self.refresh_daily():
            return False
        previous = self.get('daily_restore', {})
        if 'expected' not in previous:
            return True
        # 核对两项库存，切回手册期间可能自然恢复 1 点电量。
        if not self._resources_match(previous['expected'], resources):
            return False
        return self._commit_daily('daily_restore', {'dt': previous['dt'], 'left': previous['left'], 'settled': True})

    def check_and_update_status(self) -> None:  # 每次都运行
        self.reset_record()

    def reset_record(self) -> None:
        AppRunRecord.reset_record(self)
        self.charge_power_snapshot = [0, -1]

    @property
    def charge_power_snapshot(self) -> list[int]:
        return self.get('current_charge_power_snapshot', [0, -1])

    @charge_power_snapshot.setter
    def charge_power_snapshot(self, new_value: list[int]) -> None:
        charge_power, record_time = new_value
        self.update('current_charge_power_snapshot', [charge_power, record_time])

    def record_current_charge_power(self, charge_power: int) -> None:
        self.charge_power_snapshot = [charge_power, int(time.time())]

    def get_estimated_charge_power(self) -> int:
        charge_power, record_time = self.charge_power_snapshot
        if record_time == -1:
            return -1

        current_time = int(time.time())
        elapsed_seconds = max(0, current_time - record_time)
        recovered = int(elapsed_seconds // 360)  # 每6分钟恢复1点体力

        return min(
            charge_power + recovered,
            ChargePlanRunRecord.MAX_CHARGE_POWER,
        )
