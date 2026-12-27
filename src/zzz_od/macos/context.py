"""保持原来的应用发现路径和后端运行槽，分开处理窗口可见性与云会话状态。"""

import HIServices

from one_dragon.base.operation.application.application_run_context import (
    ApplicationRunContextStateEventEnum,
)
from zzz_od.context.zzz_context import ZContext


class MacCloudContext(ZContext):
    fixed_cloud_client = True
    # 当前 OCR 和 YOLO 后端均未接入 Core ML。
    supports_gpu_inference = False

    def init_others(self):
        # pynput 的键鼠监听在各自线程首次访问同一个 PyObjC 延迟符号会竞争。
        HIServices.AXIsProcessTrusted()
        # 本地服务不需要联网遥测。停止与暂停时需释放动作持有的按键。
        for event in (
            ApplicationRunContextStateEventEnum.STOP,
            ApplicationRunContextStateEventEnum.PAUSE,
        ):
            self.run_context.event_bus.listen_event(event, self._release_inputs)

    def _release_inputs(self, _event):
        self.controller.btn_controller.reset()

    def init_controller(self):
        super().init_controller()
        if self.controller is None:
            raise RuntimeError('请使用国服 PC 配置运行云游戏')
