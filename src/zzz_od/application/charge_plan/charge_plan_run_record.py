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

    def can_plan_daily_charge(self, instance_idx: int) -> bool:
        """同一账号同一日常进度只能确认一次。等待核对上次消耗时不再补电。"""
        previous = self.get('daily_restore', {})
        return (
            instance_idx == self.instance_idx and self.daily_dt == self.get_current_dt()
            and 0 < self.daily_left <= 60 and self.get('daily_charge_done_dt') != self.daily_dt
            and (previous.get('dt') != self.daily_dt
                 or ('expected' not in previous and self.daily_left < previous.get('left', 0)))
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
        if previous.get('dt') != self.daily_dt or 'expected' not in previous:
            return True
        charge, reserve, cells = previous['expected']
        # 核对两项库存，切回手册期间可能自然恢复 1 点电量。
        if resources[1:] != (reserve, cells) or resources[0] not in (charge, charge + 1):
            return False
        self.update('daily_restore', {'dt': previous['dt'], 'left': previous['left']})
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
