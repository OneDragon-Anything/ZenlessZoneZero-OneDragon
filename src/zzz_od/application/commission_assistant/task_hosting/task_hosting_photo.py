from __future__ import annotations

import ctypes
import time
from typing import ClassVar

import cv2
import numpy as np
from cv2.typing import MatLike

from one_dragon.base.geometry.point import Point
from one_dragon.base.geometry.rectangle import Rect
from one_dragon.base.operation.operation_edge import node_from
from one_dragon.base.operation.operation_node import operation_node
from one_dragon.base.operation.operation_round_result import OperationRoundResult
from one_dragon.utils.i18_utils import gt
from one_dragon.utils.log_utils import log
from zzz_od.application.commission_assistant.task_hosting.tracking_utils import (
    detect_overworld_screen,
)
from zzz_od.context.zzz_context import ZContext
from zzz_od.operation.zzz_operation import ZOperation

# 相机取景器右侧快门按钮旁黄色「发现目标」标识区域（实测 bbox: [1653, 476, 1749, 512]）
_VIEWFINDER_TARGET_RECT: Rect = Rect(1620, 455, 1775, 540)
# 相机取景器左上角「大师模式」区域与底部预览区（1920x1080）
_VIEWFINDER_TOP_RECT: Rect = Rect(160, 15, 440, 90)
_PREVIEW_UID_RECT: Rect = Rect(1180, 730, 1540, 840)
_CAMERA_BOTTOM_BAR_RECT: Rect = Rect(640, 900, 1900, 1075)
# 照片预览页左上角红色返回按钮中心（鼠标在预览页可见，ESC 有时不响应，直接点击最稳）
_PREVIEW_BACK_POINT: Point = Point(110, 50)

# 原地取景微调序列 (dx, dy)：先轻微低头再左右扫视，覆盖紧贴目标/低矮目标（如地面小猫）
_LOCAL_SWEEP_STEPS: tuple[tuple[int, int], ...] = (
    (0, 140),
    (320, 0),
    (-640, 0),
    (320, 140),
    (520, -100),
    (-1040, 0),
)
# 退后重开相机后的 360° 水平扫视步长（相机模式 320px ≈ 22°，18 步覆盖完整 360°+）
_FULL_SWEEP_STEP_DX: int = 320
_FULL_SWEEP_MAX_STEPS: int = 18


def _zoom_out_camera() -> None:
    """在相机取景界面连续向下滚动滚轮，将焦距拉到最广角以容纳完整任务目标。"""
    try:
        for _ in range(3):
            ctypes.windll.user32.mouse_event(0x0800, 0, 0, -600, 0)
            time.sleep(0.05)
    except Exception:
        pass


class TaskHostingPhoto(ZOperation):
    """任务托管模式下的拍照任务执行操作。

    流程：
    1. 在大世界点按 `L` 呼出相机并自动拉至最广角；
    2. 实时检测取景器快门旁黄色「发现目标」标识：
       - 若已锁定目标，立刻按 `F` 拍照；
       - 若未锁定，先在原地低头 + 左右扫视；仍未锁定（如贴脸站在目标旁）则自动退后一步重开相机并做 360° 扫视，
         一旦「发现目标」亮起立刻停转按 `F` 拍照；
    3. 拍摄进入照片预览页后，点击左上角返回按钮退出预览并按 `ESC` 退出相机（若直接触发任务剧情则立即交还主循环）。
    """

    STATUS_PHOTO_DONE: ClassVar[str] = '拍照完成'

    def __init__(self, ctx: ZContext, pause_in_background: bool = False) -> None:
        ZOperation.__init__(
            self,
            ctx,
            op_name=gt('任务托管-拍照'),
            need_check_game_win=False,
        )
        self._pause_in_background: bool = pause_in_background
        self._zoomed_out: bool = False
        self._shot_locked: bool = False
        self._local_idx: int = 0
        self._did_step_back: bool = False
        self._stepping_back: bool = False
        self._full_sweep_steps: int = 0
        self._non_camera_frames: int = 0
        self._open_attempts: int = 0
        self._reopen_attempts: int = 0
        self._step_back_exit_attempts: int = 0
        self._shoot_press_attempts: int = 0

    def handle_init(self) -> None:
        self._zoomed_out = False
        self._shot_locked = False
        self._local_idx = 0
        self._did_step_back = False
        self._stepping_back = False
        self._full_sweep_steps = 0
        self._non_camera_frames = 0
        self._open_attempts = 0
        self._reopen_attempts = 0
        self._step_back_exit_attempts = 0
        self._shoot_press_attempts = 0

    @operation_node(name='呼出相机', is_start_node=True, node_max_retry_times=8)
    def open_camera(self) -> OperationRoundResult:
        if self._pause_in_background and not self.ctx.controller.game_win.is_win_active:
            self.ctx.controller.stop_moving_forward()
            return self.round_wait(status='等待游戏切换至前台', wait=1.0)

        self.ctx.controller.stop_moving_forward()

        if self._is_in_story(self.last_screenshot):
            return self.round_success(status='已进入剧情', wait=0.2)

        if self._is_in_viewfinder(self.last_screenshot):
            return self.round_success(status='已呼出相机', wait=0.3)

        if self._is_photo_preview(self.last_screenshot):
            self.ctx.controller.click(_PREVIEW_BACK_POINT)
            return self.round_wait(status='关闭残留照片预览', wait=0.6)

        world_screen = detect_overworld_screen(self.ctx, self.last_screenshot)
        if world_screen is None:
            return self.round_success(status='已呼出相机', wait=0.4)

        self._open_attempts += 1
        if self._open_attempts > 5:
            log.warning('连续多次按 L 未能打开相机，结束本次拍照尝试')
            return self.round_fail(status='呼出相机失败', wait=0.3)
        log.info('任务托管检测到「发现目标」，点按 L 呼出相机')
        self.ctx.controller.btn_press('l', press_time=0.12)
        return self.round_wait(status='按L呼出相机', wait=0.9)

    @node_from(from_name='呼出相机', status='已呼出相机')
    @operation_node(name='对准并拍照', node_max_retry_times=40)
    def aim_and_shoot(self) -> OperationRoundResult:
        if self._pause_in_background and not self.ctx.controller.game_win.is_win_active:
            return self.round_wait(status='等待游戏切换至前台', wait=1.0)

        # 1. 若拍照后直接触发剧情对话，立刻进入收尾
        if self._is_in_story(self.last_screenshot):
            return self.round_success(status='已触发后续剧情', wait=0.2)

        world_screen = detect_overworld_screen(self.ctx, self.last_screenshot)

        # 2. 退后一步重开相机的衔接阶段
        if self._stepping_back:
            if world_screen is None:
                self._step_back_exit_attempts += 1
                if self._step_back_exit_attempts > 6:
                    log.warning('退后阶段连续多次未能退出相机，结束本次拍照尝试')
                    return self.round_fail(status='退出相机准备退后失败', wait=0.3)
                if self._is_photo_preview(self.last_screenshot):
                    self.ctx.controller.click(_PREVIEW_BACK_POINT)
                    return self.round_wait(status='关闭预览准备退后', wait=0.5)
                self.ctx.controller.btn_press('esc', press_time=0.12)
                return self.round_wait(status='退出相机准备退后', wait=0.6)
            log.info('贴脸视角未锁定拍照目标，后退一步拉开距离并重开相机')
            self.ctx.controller.move_s(press=True, press_time=0.55, release=True)
            time.sleep(0.25)
            self.ctx.controller.btn_press('l', press_time=0.12)
            self._stepping_back = False
            self._did_step_back = True
            self._zoomed_out = False
            self._full_sweep_steps = 0
            return self.round_wait(status='后退并重开相机', wait=0.9)

        if world_screen is not None:
            if self._shot_locked:
                return self.round_success(status='已返回大世界', wait=0.2)
            self._reopen_attempts += 1
            if self._reopen_attempts > 4:
                log.warning('拍照期间掉回大世界且多次重开相机失败，结束本次尝试')
                return self.round_fail(status='重开相机失败', wait=0.3)
            # 意外掉回大世界，重新按 L 进相机
            self.ctx.controller.btn_press('l', press_time=0.12)
            return self.round_wait(status='重新按L呼出相机', wait=0.9)

        # 3. 已进入照片预览界面
        if self._is_photo_preview(self.last_screenshot):
            if self._shot_locked:
                return self.round_success(status='已进入照片预览', wait=0.3)
            # 未锁定时误拍了废片，关闭预览回到取景器继续寻找目标
            self.ctx.controller.click(_PREVIEW_BACK_POINT)
            return self.round_wait(status='关闭未锁定废片预览', wait=0.6)

        # 4. 首次进入取景器先拉至最广角，最大化容纳目标人物/动物
        if not self._zoomed_out:
            _zoom_out_camera()
            self._zoomed_out = True
            return self.round_wait(status='拉远广角焦距', wait=0.25)

        # 5. 检查快门旁是否亮起黄色「发现目标」标识：命中即立刻按 F 拍照！
        if self._is_viewfinder_target_locked(self.last_screenshot):
            self._shoot_press_attempts += 1
            if self._shoot_press_attempts > 4:
                log.warning('多次按 F 拍照未进入预览或剧情，结束本次尝试')
                return self.round_success(status='完成拍照尝试', wait=0.5)
            self._shot_locked = True
            log.info('相机取景器已锁定「发现目标」，按 F 执行拍照')
            self.ctx.controller.btn_press('f', press_time=0.15)
            return self.round_wait(status='锁定目标按F拍照', wait=1.1)

        # 6. 尚未锁定：Phase 1 原地低头与左右扫视
        if not self._did_step_back:
            if self._local_idx < len(_LOCAL_SWEEP_STEPS):
                dx, dy = _LOCAL_SWEEP_STEPS[self._local_idx]
                self._local_idx += 1
                self.ctx.controller.move_mouse_relative(dx, dy)
                return self.round_wait(
                    status=f'取景器微调寻找目标 ({self._local_idx}/{len(_LOCAL_SWEEP_STEPS)})',
                    wait=0.25,
                )
            # 原地扫视一轮未命中，说明大概率站得太近（如贴脸 NPC/地面小动物），退后一步拉开取景距离
            self._stepping_back = True
            return self.round_wait(status='准备后退拉开距离', wait=0.15)

        # 7. Phase 2 退后重开相机后做 360° 水平扫视，边扫边检测「发现目标」
        if self._full_sweep_steps < _FULL_SWEEP_MAX_STEPS:
            self._full_sweep_steps += 1
            dy = 50 if self._full_sweep_steps == 1 else 0
            self.ctx.controller.move_mouse_relative(_FULL_SWEEP_STEP_DX, dy)
            return self.round_wait(
                status=f'广角360°搜寻拍照目标 ({self._full_sweep_steps}/{_FULL_SWEEP_MAX_STEPS})',
                wait=0.22,
            )

        # 兜底：若扫完一圈仍未触发黄色标识，按一次 F 结束本次尝试交还主循环
        self._shot_locked = True
        self.ctx.controller.btn_press('f', press_time=0.15)
        return self.round_success(status='兜底拍摄尝试', wait=1.0)

    @node_from(from_name='呼出相机', status='已进入剧情')
    @node_from(from_name='对准并拍照')
    @operation_node(name='退出相机', node_max_retry_times=10)
    def exit_camera(self) -> OperationRoundResult:
        if self._pause_in_background and not self.ctx.controller.game_win.is_win_active:
            return self.round_wait(status='等待游戏切换至前台', wait=1.0)

        # 1. 已切入剧情对话或回到大世界 → 拍照任务完成
        if self._is_in_story(self.last_screenshot):
            return self.round_success(status=self.STATUS_PHOTO_DONE, wait=0.2)

        world_screen = detect_overworld_screen(self.ctx, self.last_screenshot)
        if world_screen is not None:
            return self.round_success(status=self.STATUS_PHOTO_DONE, wait=0.4)

        # 2. 弹出确认框时优先点击确认
        for screen_name, area_name in (
            ('大世界', '对话框确认'),
            ('委托助手', '对话框确认'),
        ):
            res = self.round_by_find_and_click_area(
                self.last_screenshot,
                screen_name,
                area_name,
                pre_delay=0.1,
                success_wait=0.8,
                retry_wait=0.0,
            )
            if res.is_success:
                return self.round_wait(status='确认拍照弹窗', wait=0.8)

        # 3. 照片预览页：优先点击左上角红色返回按钮（该页面鼠标可见，直接点返回最可靠）
        if self._is_photo_preview(self.last_screenshot):
            self._non_camera_frames = 0
            self.ctx.controller.click(_PREVIEW_BACK_POINT)
            return self.round_wait(status='点击返回退出照片预览', wait=0.7)

        # 4. 取景器界面：按 ESC 退出相机
        if self._is_in_viewfinder(self.last_screenshot):
            self._non_camera_frames = 0
            self.ctx.controller.btn_press('esc', press_time=0.12)
            return self.round_retry(status='按ESC退出相机', wait=0.7)

        # 5. 若底部存在「完成 / 确认 / 退出 / 关闭」文字按钮则点击（严禁误点「重新拍摄」）
        bottom_ocr = self.ctx.ocr_service.get_ocr_result_list(
            image=self.last_screenshot,
            rect=_CAMERA_BOTTOM_BAR_RECT,
            crop_first=True,
        )
        for item in bottom_ocr:
            text = (item.data or '').strip()
            if not text or '重' in text or '保存' in text:
                continue
            if any(kw in text for kw in ('完成', '确认', '继续', '关闭', '退出')):
                self._non_camera_frames = 0
                log.info('拍照界面点击收尾按钮: %s (%s)', text, item.center)
                self.ctx.controller.click(item.center)
                return self.round_wait(status=f'拍照点击 {text}', wait=0.8)

        # 6. 既不是取景器也不是照片预览页：大概率已切入黑屏/无跳过键过场对话，确认 2 帧后立刻交还主循环
        self._non_camera_frames += 1
        if self._non_camera_frames >= 2:
            return self.round_success(status=self.STATUS_PHOTO_DONE, wait=0.2)
        return self.round_wait(status='确认离开相机界面', wait=0.4)

    def _is_viewfinder_target_locked(self, screen: MatLike) -> bool:
        """检测相机取景器右侧快门按钮旁是否亮起黄色「发现目标」标识。"""
        if screen is None or screen.ndim != 3:
            return False
        img_h, img_w = screen.shape[:2]
        if img_w < _VIEWFINDER_TARGET_RECT.x2 or img_h < _VIEWFINDER_TARGET_RECT.y2:
            return False
        roi = screen[
            _VIEWFINDER_TARGET_RECT.y1 : _VIEWFINDER_TARGET_RECT.y2,
            _VIEWFINDER_TARGET_RECT.x1 : _VIEWFINDER_TARGET_RECT.x2,
        ]
        hsv = cv2.cvtColor(roi, cv2.COLOR_RGB2HSV)
        yellow_mask = cv2.inRange(hsv, (18, 130, 170), (36, 255, 255))
        yellow_px = int(np.count_nonzero(yellow_mask))
        if yellow_px < 450:
            return False
        # 实测亮起时约 2400px，未亮起时仅 0~2px；>=1200px 直接判命中，中区间叠加 OCR 复核
        if yellow_px >= 1200:
            return True
        ocr_list = self.ctx.ocr_service.get_ocr_result_list(
            image=screen,
            rect=_VIEWFINDER_TARGET_RECT,
            crop_first=True,
        )
        return any('发现' in (item.data or '') or '目标' in (item.data or '') for item in ocr_list)

    def _is_in_viewfinder(self, screen: MatLike) -> bool:
        """判断是否处于相机取景器界面（左上角显示「大师模式」开关）。"""
        ocr_list = self.ctx.ocr_service.get_ocr_result_list(
            image=screen,
            rect=_VIEWFINDER_TOP_RECT,
            crop_first=True,
        )
        return any('大师' in (item.data or '') or '模式' in (item.data or '') for item in ocr_list)

    def _is_photo_preview(self, screen: MatLike) -> bool:
        """判断是否已拍下照片并处于照片预览界面（含相框 UID 标识或底部预览按钮，且无取景器大师模式栏）。"""
        if self._is_in_viewfinder(screen):
            return False
        uid_ocr = self.ctx.ocr_service.get_ocr_result_list(
            image=screen,
            rect=_PREVIEW_UID_RECT,
            crop_first=True,
        )
        if any('UID' in (item.data or '').upper() for item in uid_ocr):
            return True
        bottom_ocr = self.ctx.ocr_service.get_ocr_result_list(
            image=screen,
            rect=_CAMERA_BOTTOM_BAR_RECT,
            crop_first=True,
        )
        for item in bottom_ocr:
            text = (item.data or '').strip()
            if any(kw in text for kw in ('保存', '重新拍摄', '重拍', '分享', '确认', '完成')):
                return True
        return False

    def _is_in_story(self, screen: MatLike) -> bool:
        """判断是否已进入拍照后的剧情或对话界面（使用已配置的「文本-剧情右上角」区域）。"""
        area = self.ctx.screen_loader.get_area('委托助手', '文本-剧情右上角')
        if area is None:
            return False
        ocr_list = self.ctx.ocr_service.get_ocr_result_list(
            image=screen,
            rect=area.rect,
            crop_first=True,
        )
        return any(
            any(kw in (item.data or '') for kw in ('菜单', '跳过', '自动'))
            for item in ocr_list
        )
