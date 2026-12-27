import time

from one_dragon.base.operation.application_run_record import AppRunRecord
from zzz_od.application.charge_plan.charge_plan_config import ChargePlanConfig
from zzz_od.application.charge_plan.daily_charge import DailyCharge, Resources


class ChargePlanRunRecord(AppRunRecord):
    MAX_CHARGE_POWER = 240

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

    def accepts_daily_progress(self, left: int) -> bool:
        """出战前写入本场结算后的剩余目标上限，重启后仍须等到进度更新。"""
        last = self.get('daily_deploy', {})
        return last.get('dt') != self.daily_dt or left <= last.get('max_left', 0)

    @staticmethod
    def _resources_match(expected: list[int] | None, actual: Resources) -> bool:
        return bool(expected and len(expected) == 3 and tuple(expected[1:]) == actual[1:]
                    and actual[0] in (expected[0], expected[0] + 1))

    def begin_daily_deploy(self) -> None:
        charge, reserve, batteries = self.daily_resources
        previous = self.get('daily_deploy', {})
        current = {
            'dt': self.daily_dt, 'left': self.daily_left, 'max_left': max(0, self.daily_left - self.daily_cost),
            'expected': [charge - self.daily_cost, reserve, batteries],
        }
        # 新日仍可使用现有电量，但不能用新一场覆盖未核实的旧消耗。
        if previous.get('unresolved') or (previous and not previous.get('settled')):
            current['unresolved'] = previous.get('unresolved', previous)
        self.update('daily_deploy', current)

    def verify_daily_deploy(self, resources: Resources) -> None:
        previous = self.get('daily_deploy', {})
        if (previous and not previous.get('settled') and self.daily_dt == self.get_current_dt()
                and self.accepts_daily_progress(self.daily_left)
                and self._resources_match(previous.get('expected'), resources)):
            self.update('daily_deploy', {**previous, 'settled': True})

    def can_plan_daily_charge(self, instance_idx: int) -> bool:
        """同一账号同一日常进度只能确认一次。等待核对上次消耗时不再补电。"""
        previous = self.get('daily_restore', {})
        deploy = self.get('daily_deploy', {})
        return (
            instance_idx == self.instance_idx and self.daily_dt == self.get_current_dt()
            and 0 < self.daily_left <= 60 and self.get('daily_charge_done_dt') != self.daily_dt
            and self.accepts_daily_progress(self.daily_left)
            and (not deploy or (deploy.get('settled') is True and not deploy.get('unresolved')))
            and 'expected' not in previous
            and (previous.get('dt') != self.daily_dt or self.daily_left < previous.get('left', 0))
        )

    def begin_daily_restore(self, instance_idx: int) -> bool:
        """先保存本次预期变化，防止确认后中断导致重复消耗。"""
        if self.daily_charge is None or not self.can_plan_daily_charge(instance_idx):
            return False
        if not self.file_path:
            return False
        self.update('daily_restore', {
            'dt': self.daily_dt, 'left': self.daily_left, 'expected': list(self.daily_charge.after),
        })
        return True

    def verify_daily_restore(self, resources: Resources) -> bool:
        previous = self.get('daily_restore', {})
        if self.daily_dt != self.get_current_dt():
            return False
        if 'expected' not in previous:
            return True
        # 核对两项库存，切回手册期间可能自然恢复 1 点电量。
        if not self._resources_match(previous['expected'], resources):
            return False
        self.update('daily_restore', {'dt': previous['dt'], 'left': previous['left'], 'settled': True})
        return True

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
