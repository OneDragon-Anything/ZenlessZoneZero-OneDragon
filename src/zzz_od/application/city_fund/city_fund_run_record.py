from one_dragon.base.operation.application_run_record import AppRunRecord

# 页面上的剩余时间最多只显示到「天」，真正的结束时间可能比推算的早不到一天
PERIOD_END_TOLERANCE_SECONDS: int = 24 * 3600

# 两期之间的空档一般两三天；超过这个时长还找不到丽都城募，就不再当作空档期处理
MAX_PERIOD_GAP_SECONDS: int = 7 * 24 * 3600


class CityFundRunRecord(AppRunRecord):

    def __init__(self, instance_idx: int | None = None, game_refresh_hour_offset: int = 0):
        AppRunRecord.__init__(
            self,
            'city_fund',
            instance_idx=instance_idx,
            game_refresh_hour_offset=game_refresh_hour_offset
        )

    @property
    def period_end_time(self) -> float:
        """
        本期丽都城募的结束时间(时间戳 秒)。0 表示还没有记录。

        每次打开丽都城募页面时 按「本期剩余」推算并刷新；每天重置运行状态时不清空。
        """
        return self.get('period_end_time', 0)

    @period_end_time.setter
    def period_end_time(self, new_value: float) -> None:
        self.update('period_end_time', new_value)

    def record_period_end(self, remaining_seconds: int, now: float) -> None:
        """
        按页面上的剩余时间 记录本期结束时间

        Args:
            remaining_seconds: 页面显示的本期剩余时间(秒)
            now: 当前时间戳(秒)
        """
        self.period_end_time = now + remaining_seconds

    def is_in_period_gap(self, now: float) -> bool:
        """
        当前是否处于两期丽都城募之间的空档期

        需要有本期结束时间的记录 且当前时间落在
        [结束时间 - 容差, 结束时间 + 最长空档) 之内。

        Args:
            now: 当前时间戳(秒)

        Returns:
            bool: 是否处于空档期
        """
        end_time = self.period_end_time
        if end_time <= 0:
            return False
        return end_time - PERIOD_END_TOLERANCE_SECONDS <= now < end_time + MAX_PERIOD_GAP_SECONDS
