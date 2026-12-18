import os
from typing import List, Optional

from cv2.typing import MatLike

from one_dragon.base.screen.template_info import (
    TEMPLATE_CONFIG_FILE_NAME,
    TEMPLATE_MASK_FILE_NAME,
    TEMPLATE_RAW_FILE_NAME,
    TemplateInfo,
    get_template_root_dir_path,
    is_template_existed,
)


class TemplateLoader:

    def __init__(self):
        self.template: dict[str, TemplateInfo] = {}

    def get_all_template_info_from_disk(self, need_raw: bool = True, need_config: bool = False) -> List[TemplateInfo]:
        """
        从硬盘加载模板信息
        模板存放在 assets/template 中，再按二级目录区分，例如 assets/template/x/y/
        x = 页面或者类别
        y = 具体的模板文件夹
        :param need_raw: 至少需要有扣出来的原图 开发工具中使用=False
        :param need_config: 是否需要有模板的配置文件 开发工具中使用=True
        :return:
        """
        info_list: List[TemplateInfo] = []

        template_dir = get_template_root_dir_path()
        for sub_entry_1 in os.scandir(template_dir):
            if not sub_entry_1.is_dir():
                continue
            for sub_entry_2 in os.scandir(sub_entry_1.path):
                if not sub_entry_2.is_dir():
                    continue
                # 直接用目录项文件名判断文件是否存在，避免每个模板重复多次 stat
                file_names = {entry.name for entry in os.scandir(sub_entry_2.path)}
                has_raw = TEMPLATE_RAW_FILE_NAME in file_names
                has_mask = TEMPLATE_MASK_FILE_NAME in file_names
                has_config = TEMPLATE_CONFIG_FILE_NAME in file_names
                if not has_raw and not has_mask and not has_config:
                    continue
                if need_raw and not has_raw:
                    continue
                if need_config and not has_config:
                    continue

                info_list.append(TemplateInfo(sub_entry_1.name, sub_entry_2.name))

        return info_list

    def load_template(self, sub_dir: str, template_id: str, only_mask: bool = False) -> Optional[TemplateInfo]:
        """
        加载某个模板到内存
        :param sub_dir: 子文件夹
        :param template_id: 模板id
        :param only_mask:
        :return: 模板图片
        """
        if not is_template_existed(sub_dir, template_id, need_raw=False):
            return None
        template: TemplateInfo = TemplateInfo(sub_dir, template_id)

        key = '%s:%s' % (sub_dir, template_id)
        self.template[key] = template
        return template

    def get_template(self, sub_dir: str, template_id: str) -> TemplateInfo:
        """
        获取某个模板 会存在内容
        :param sub_dir: 子文件夹
        :param template_id: 模板id
        :return: 模板图片
        """
        key = '%s:%s' % (sub_dir, template_id)
        if key in self.template:
            return self.template[key]
        else:
            return self.load_template(sub_dir, template_id)

    def get_template_mask(self, sub_dir: str, template_id: str) -> MatLike:
        """
        获取某个模板的掩码
        :param sub_dir: 子文件夹
        :param template_id: 模板id
        :return: 模板图片
        """
        key = '%s:%s' % (sub_dir, template_id)
        if key in self.template:
            return self.template[key].mask
        else:
            return self.load_template(sub_dir, template_id, only_mask=True).mask
