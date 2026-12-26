from enum import Enum

from cv2.typing import MatLike

from one_dragon.utils.i18_utils import gt


class AgentTypeEnum(Enum):

    ATTACK = '强攻'
    STUN = '击破'
    SUPPORT = '支援'
    DEFENSE = '防护'
    ANOMALY = '异常'
    RUPTURE = '命破'
    ARMORER = '锋御'
    UNKNOWN = '未知'

    @classmethod
    def from_name(cls, name):
        if name in AgentTypeEnum.__members__:
            return cls[name]
        else:
            return cls.UNKNOWN


class DmgTypeEnum(Enum):

    ELECTRIC = '电属性'
    ETHER = '以太属性'
    PHYSICAL = '物理属性'
    FIRE = '火属性'
    ICE = '冰属性'
    WIND = '风属性'
    LUMIFLUX = '流明属性'
    LIAOYUAN = '燎源属性'
    UNKNOWN = '未知'

    @classmethod
    def from_name(cls, name):
        if name in DmgTypeEnum.__members__:
            return cls[name]
        else:
            return cls.UNKNOWN

    @classmethod
    def from_value(cls, value: str):
        for name in DmgTypeEnum.__members__:
            enum = cls[name]
            if enum.value == value:
                return enum

        return cls.UNKNOWN


class RareTypeEnum(Enum):

    S = 'S'
    A = 'A'
    UNKNOWN = '未知'

    @classmethod
    def from_name(cls, name):
        if name in RareTypeEnum.__members__:
            return cls[name]
        else:
            return cls.UNKNOWN


class AgentStateCheckWay(Enum):

    COLOR_RANGE_CONNECT = 1  # 根据颜色 在特定范围里匹配找连通块的数量
    BACKGROUND_GRAY_RANGE_LENGTH = 2  # 根据背景的灰度颜色 在特定范围里反推横条的长度
    COLOR_RANGE_EXIST = 3  # 根据颜色 在特定范围里匹配是否出现
    FOREGROUND_COLOR_RANGE_LENGTH = 4  # 根据前景颜色 在特定范围里计算横条的长度
    FOREGROUND_GRAY_RANGE_LENGTH = 5  # 根据前景的灰度颜色 在特定范围里计算横条的长度
    TEMPLATE_FOUND = 6  # 根据模板识别是否存在
    TEMPLATE_NOT_FOUND = 7  # 根据模板识别不存在
    COLOR_CHANNEL_MAX_RANGE_EXIST = 8  # 根据颜色通道的最大值 在特定范围里匹配是否出现
    COLOR_CHANNEL_EQUAL_RANGE_CONNECT = 9  # 在特定范围里匹配找三色相等的像素点数量


class AgentStateDef:

    def __init__(self, state_name: str,
                 check_way: AgentStateCheckWay,
                 template_id: str,
                 lower_color: MatLike | tuple | int = None,
                 upper_color: MatLike | tuple | int = None,
                 hsv_color: MatLike | tuple | int = None,
                 hsv_color_diff: MatLike | tuple | int = None,
                 connect_cnt: int | None = None,
                 split_color_range: list[MatLike | int] | None = None,
                 max_length: int = 100,
                 min_value_trigger_state: int | None = None,
                 template_threshold: float | None = None,
                 clear_on_zero: bool = False,  # 新增属性，当检测值为0时，是否清除状态
                 ):
        self.state_name: str = state_name
        self.template_id: str = template_id
        self.check_way: AgentStateCheckWay = check_way

        # 需要匹配的颜色范围RGB
        self.lower_color: MatLike | int = lower_color
        self.upper_color: MatLike | int = upper_color

        # 需要匹配的颜色范围HVS
        self.hsv_color: MatLike | int = hsv_color
        self.hsv_color_diff: MatLike | int = hsv_color_diff

        # 匹配用于分割的颜色范围 类似能量条的中间有空白时使用
        self.split_color_range: list[MatLike | int] | None = split_color_range

        # 判断连通块时 所需的最小像素点数量
        self.connect_cnt: int | None = connect_cnt

        # 判断长度时 用于调整最大长度 例如能量最大值是120
        self.max_length: int = max_length

        # 触发这个状态的最小状态值
        self.min_value_trigger_state: int = 0  # 默认为0 即有识别就触发
        if min_value_trigger_state is not None:
            self.min_value_trigger_state = min_value_trigger_state
        elif self.check_way == AgentStateCheckWay.COLOR_RANGE_EXIST:
            # 判断存在与否的话 默认为1 即只有存在的时候才触发记录
            self.min_value_trigger_state = 1

        # 模板匹配
        self.template_threshold: float = template_threshold


class CommonAgentStateEnum(Enum):

    ENERGY_31 = AgentStateDef('前台-能量', AgentStateCheckWay.FOREGROUND_GRAY_RANGE_LENGTH,
                              lower_color=90, upper_color=255, template_id='energy_3_1',
                              split_color_range=[0, 30], max_length=120)
    ENERGY_32 = AgentStateDef('后台-1-能量', AgentStateCheckWay.FOREGROUND_GRAY_RANGE_LENGTH,
                              lower_color=90, upper_color=255, template_id='energy_3_2',
                              split_color_range=[0, 30], max_length=120)
    ENERGY_33 = AgentStateDef('后台-2-能量', AgentStateCheckWay.FOREGROUND_GRAY_RANGE_LENGTH,
                              lower_color=90, upper_color=255, template_id='energy_3_3',
                              split_color_range=[0, 30], max_length=120)
    ENERGY_21 = AgentStateDef('前台-能量', AgentStateCheckWay.FOREGROUND_GRAY_RANGE_LENGTH,
                              lower_color=90, upper_color=255, template_id='energy_2_1',
                              split_color_range=[0, 30], max_length=120)
    ENERGY_22 = AgentStateDef('后台-1-能量', AgentStateCheckWay.FOREGROUND_GRAY_RANGE_LENGTH,
                              lower_color=90, upper_color=255, template_id='energy_2_2',
                              split_color_range=[0, 30], max_length=120)

    SPECIAL_31 = AgentStateDef('前台-特殊技可用', AgentStateCheckWay.COLOR_RANGE_CONNECT,
                               template_id='special_3_1', hsv_color=(0, 0, 255), hsv_color_diff=(90, 255, 50),
                                     connect_cnt=200)
    SPECIAL_32 = AgentStateDef('后台-1-特殊技可用', AgentStateCheckWay.COLOR_CHANNEL_MAX_RANGE_EXIST,
                               template_id='energy_3_2', min_value_trigger_state=0,  # 不存在的时候 也需要触发一个清除
                               lower_color=150, upper_color=255, connect_cnt=10)
    SPECIAL_33 = AgentStateDef('后台-2-特殊技可用', AgentStateCheckWay.COLOR_CHANNEL_MAX_RANGE_EXIST,
                               template_id = 'energy_3_3', min_value_trigger_state=0,  # 不存在的时候 也需要触发一个清除
                               lower_color=150, upper_color=255, connect_cnt=10)
    SPECIAL_21 = AgentStateDef('前台-特殊技可用', AgentStateCheckWay.COLOR_RANGE_CONNECT,
                               template_id='special_3_1', hsv_color=(0, 0, 255), hsv_color_diff=(90, 255, 50),
                                     connect_cnt=200)
    SPECIAL_22 = AgentStateDef('后台-1-特殊技可用', AgentStateCheckWay.COLOR_CHANNEL_MAX_RANGE_EXIST,
                               template_id='energy_2_2', min_value_trigger_state=0,  # 不存在的时候 也需要触发一个清除
                               lower_color=150, upper_color=255, connect_cnt=10)

    ULTIMATE_31 = AgentStateDef('前台-终结技可用', AgentStateCheckWay.COLOR_RANGE_CONNECT,
                                template_id='ultimate_3_1', hsv_color=(0, 0, 255), hsv_color_diff=(90, 255, 50),
                                     connect_cnt=1000)
    ULTIMATE_32 = AgentStateDef('后台-1-终结技可用', AgentStateCheckWay.COLOR_RANGE_EXIST,
                                template_id='ultimate_3_2', min_value_trigger_state=0,  # 不存在的时候 也需要触发一个清除
                                lower_color=(250, 150, 20), upper_color=(255, 255, 70), connect_cnt=5)
    ULTIMATE_33 = AgentStateDef('后台-2-终结技可用', AgentStateCheckWay.COLOR_RANGE_EXIST,
                                template_id='ultimate_3_3', min_value_trigger_state=0,  # 不存在的时候 也需要触发一个清除
                                lower_color=(250, 150, 20), upper_color=(255, 255, 70), connect_cnt=5)
    ULTIMATE_21 = AgentStateDef('前台-终结技可用', AgentStateCheckWay.COLOR_RANGE_CONNECT,
                                template_id='ultimate_3_1', hsv_color=(0, 0, 255), hsv_color_diff=(90, 255, 50),
                                     connect_cnt=1000)
    ULTIMATE_22 = AgentStateDef('后台-1-终结技可用', AgentStateCheckWay.COLOR_RANGE_EXIST,
                                template_id='ultimate_2_2', min_value_trigger_state=0,  # 不存在的时候 也需要触发一个清除
                                lower_color=(250, 150, 20), upper_color=(255, 255, 70), connect_cnt=5)

    LIFE_DEDUCTION_31 = AgentStateDef('前台-血量扣减', AgentStateCheckWay.FOREGROUND_COLOR_RANGE_LENGTH,
                                   lower_color=(140, 30, 30), upper_color=(160, 50, 50), template_id='life_deduction_3_1',
                                   min_value_trigger_state=1)
    LIFE_DEDUCTION_21 = AgentStateDef('前台-血量扣减', AgentStateCheckWay.FOREGROUND_COLOR_RANGE_LENGTH,
                                   lower_color=(140, 30, 30), upper_color=(160, 50, 50), template_id='life_deduction_2_1',
                                   min_value_trigger_state=1)

    GUARD_BREAK = AgentStateDef('格挡-破碎', AgentStateCheckWay.COLOR_CHANNEL_EQUAL_RANGE_CONNECT,
                              template_id='guard_break', min_value_trigger_state=0,
                              lower_color=0, upper_color=255, connect_cnt=10000)  # 需要足够多的面积保证不会误判

    SWITCH_BAN = AgentStateDef('切人-冷却', AgentStateCheckWay.COLOR_RANGE_EXIST,
                              template_id='switch_ban', min_value_trigger_state=0,
                              hsv_color=(45, 35, 85), hsv_color_diff=(45, 50, 93),
                              connect_cnt=2000)


class Agent:

    def __init__(self, agent_id: str, agent_name: str,
                 rare_type: RareTypeEnum,
                 agent_type: AgentTypeEnum,
                 dmg_type: DmgTypeEnum,
                 template_id_list: list[str],
                 state_list: list[AgentStateDef] | None = None,
                 ):
        """
        代理人
        """
        self.agent_id: str = agent_id  # 代理人的英文名称
        self.template_id: str = agent_id
        self.agent_name: str = agent_name  # 代理人的中文名称
        self.rare_type: RareTypeEnum = rare_type  # 稀有等级

        self.agent_type: AgentTypeEnum = agent_type  # 角色类型
        self.dmg_type: DmgTypeEnum = dmg_type  # 伤害类型

        # 同一角色的多个头像变体，每个变体允许只配置部分场景模板，识别时跳过缺失模板并继续尝试其他变体
        self.template_id_list: list[str] = template_id_list
        self.state_list: list[AgentStateDef] = state_list  # 可能有的状态

    def get_template_id_priority_list(self, specific_template_id: str | None = None) -> list[str]:
        """返回头像模板匹配顺序：上次命中的模板优先，其余保持配置顺序且不重复。"""
        template_id_list = self.template_id_list.copy()
        if specific_template_id is not None:
            template_id_list.insert(0, specific_template_id)
        return list(dict.fromkeys(template_id_list))

    @property
    def agent_type_str(self) -> str:
        return gt(self.agent_type.value)


class AgentEnum(Enum):

    ANBY = Agent('anby', '安比', RareTypeEnum.A, AgentTypeEnum.STUN, DmgTypeEnum.ELECTRIC, ['anby'])
    ANTON = Agent('anton', '安东', RareTypeEnum.A, AgentTypeEnum.ATTACK, DmgTypeEnum.ELECTRIC, ['anton'])
    BEN = Agent('ben', '本', RareTypeEnum.A, AgentTypeEnum.DEFENSE, DmgTypeEnum.FIRE, ['ben'])
    BILLY = Agent('billy', '比利', RareTypeEnum.A, AgentTypeEnum.ATTACK, DmgTypeEnum.ELECTRIC, ['billy'])
    CORIN = Agent('corin', '可琳', RareTypeEnum.A, AgentTypeEnum.ATTACK, DmgTypeEnum.PHYSICAL, ['corin'])
    ELLEN = Agent('ellen', '艾莲', RareTypeEnum.S, AgentTypeEnum.ATTACK, DmgTypeEnum.ICE, ['ellen', 'ellen_on_campus'],
                  state_list=[AgentStateDef('艾莲-急冻充能', AgentStateCheckWay.COLOR_RANGE_CONNECT,
                                            template_id='ellen', lower_color=(200, 245, 250), upper_color=(255, 255, 255), connect_cnt=2)])
    GRACE = Agent('grace', '格莉丝', RareTypeEnum.S, AgentTypeEnum.ANOMALY, DmgTypeEnum.ELECTRIC, ['grace'],
                      state_list=[AgentStateDef('格莉丝-电能', AgentStateCheckWay.COLOR_RANGE_CONNECT,
                                                template_id='grace',
                                                hsv_color=(0, 255, 255), hsv_color_diff=(20, 255, 50),
                                                connect_cnt=2)])
    KOLEDA = Agent('koleda', '珂蕾妲', RareTypeEnum.S, AgentTypeEnum.STUN, DmgTypeEnum.FIRE, ['koleda'])
    LUCY = Agent('lucy', '露西', RareTypeEnum.A, AgentTypeEnum.SUPPORT, DmgTypeEnum.FIRE, ['lucy', 'lucy_princess_on_holiday'])
    LYCAON = Agent('lycaon', '莱卡恩', RareTypeEnum.S, AgentTypeEnum.STUN, DmgTypeEnum.ICE, ['lycaon'])
    NEKOMATA = Agent('nekomata', '猫又', RareTypeEnum.S, AgentTypeEnum.ATTACK, DmgTypeEnum.PHYSICAL, ['nekomata'])
    NICOLE = Agent('nicole', '妮可', RareTypeEnum.A, AgentTypeEnum.SUPPORT, DmgTypeEnum.ETHER, ['nicole', 'nicole_cunning_cutie'],)
    PIPER = Agent('piper', '派派', RareTypeEnum.A, AgentTypeEnum.ANOMALY, DmgTypeEnum.PHYSICAL, ['piper'])
    RINA = Agent('rina', '丽娜', RareTypeEnum.S, AgentTypeEnum.SUPPORT, DmgTypeEnum.ELECTRIC, ['rina'])
    SOLDIER_11 = Agent('soldier_11', '11号', RareTypeEnum.S, AgentTypeEnum.ATTACK, DmgTypeEnum.FIRE, ['soldier_11'])
    SOUKAKU = Agent('soukaku', '苍角', RareTypeEnum.A, AgentTypeEnum.SUPPORT, DmgTypeEnum.ICE, ['soukaku'],
                  state_list=[AgentStateDef('苍角-涡流', AgentStateCheckWay.COLOR_RANGE_CONNECT,
                                            template_id='soukaku', lower_color=(0, 220, 220), upper_color=(175, 255, 255), connect_cnt=15)])

    ZHU_YUAN = Agent('zhu_yuan', '朱鸢', RareTypeEnum.S, AgentTypeEnum.ATTACK, DmgTypeEnum.ETHER, ['zhu_yuan'],
                     state_list=[AgentStateDef('朱鸢-子弹数', AgentStateCheckWay.COLOR_RANGE_CONNECT,
                                               template_id='zhu_yuan', lower_color=(240, 60, 0), upper_color=(255, 180, 20), connect_cnt=5)])

    QINGYI = Agent('qingyi', '青衣', RareTypeEnum.S, AgentTypeEnum.STUN, DmgTypeEnum.ELECTRIC, ['qingyi'],
                     state_list=[AgentStateDef('青衣-电压', AgentStateCheckWay.BACKGROUND_GRAY_RANGE_LENGTH,
                                               template_id='qingyi', lower_color=0, upper_color=70)])

    JANE_DOE = Agent('jane_doe', '简', RareTypeEnum.S, AgentTypeEnum.ANOMALY, DmgTypeEnum.PHYSICAL, ['jane_doe', 'jane_doe_nocturne_of_light'],
                     state_list=[AgentStateDef('简-萨霍夫跳', AgentStateCheckWay.COLOR_RANGE_EXIST,
                                               template_id='jane_attack', hsv_color=(0, 255, 255), hsv_color_diff=(10, 100, 150), connect_cnt=5),
                                 AgentStateDef('简-狂热心流', AgentStateCheckWay.FOREGROUND_COLOR_RANGE_LENGTH,
                                               template_id='jane_red', lower_color=(200, 20, 20), upper_color=(255, 255, 255), connect_cnt=10)
                                 ])

    SETH_LOWELL = Agent('seth_lowell', '赛斯', RareTypeEnum.A, AgentTypeEnum.DEFENSE, DmgTypeEnum.ELECTRIC, ['seth_lowell'],
                     state_list=[AgentStateDef('赛斯-意气', AgentStateCheckWay.BACKGROUND_GRAY_RANGE_LENGTH,
                                               template_id='seth_lowell', lower_color=0, upper_color=10)])

    CAESAR_KING = Agent('caesar_king', '凯撒', RareTypeEnum.S, AgentTypeEnum.DEFENSE, DmgTypeEnum.PHYSICAL, ['caesar_king'])

    BURNICE_WHITE = Agent('burnice_white', '柏妮思', RareTypeEnum.S, AgentTypeEnum.ANOMALY, DmgTypeEnum.FIRE, ['burnice_white'],
                          state_list=[AgentStateDef('柏妮思-燃点', AgentStateCheckWay.FOREGROUND_COLOR_RANGE_LENGTH,
                                                    template_id='burnice_white',
                                                    hsv_color=(20, 255, 255), hsv_color_diff=(20, 200, 100),
                                                    max_length=100)
                                      ])

    YANAGI = Agent('yanagi', '柳', RareTypeEnum.S, AgentTypeEnum.ANOMALY, DmgTypeEnum.ELECTRIC, ['yanagi'])
    LIGHTER = Agent('lighter', '莱特', RareTypeEnum.S, AgentTypeEnum.STUN, DmgTypeEnum.FIRE, ['lighter'],
                    state_list=[AgentStateDef('莱特-士气', AgentStateCheckWay.BACKGROUND_GRAY_RANGE_LENGTH,
                                              'lighter', lower_color=0, upper_color=50)])

    ASABA_HARUMASA = Agent('asaba_harumasa', '悠真', RareTypeEnum.S, AgentTypeEnum.ATTACK, DmgTypeEnum.ELECTRIC, ['asaba_harumasa'])
    HOSHIMI_MIYABI = Agent('hoshimi_miyabi', '雅', RareTypeEnum.S, AgentTypeEnum.ANOMALY, DmgTypeEnum.ICE, ['hoshimi_miyabi', 'hoshimi_miyabi_dignified_blossom'],
                           state_list=[AgentStateDef('雅-落霜', AgentStateCheckWay.COLOR_RANGE_CONNECT,'hoshimi_miyabi',
                                                     hsv_color=(90,255,255), hsv_color_diff=(60,255,50), connect_cnt=5)])

    ASTRA_YAO = Agent('astra_yao', '耀嘉音', RareTypeEnum.S, AgentTypeEnum.SUPPORT, DmgTypeEnum.ETHER, ['astra_yao', 'astra_yao_chandelier'],)

    EVELYN_CHEVALIER = Agent('evelyn_chevalier', '伊芙琳', RareTypeEnum.S, AgentTypeEnum.ATTACK, DmgTypeEnum.FIRE, ['evelyn_chevalier'],
                             state_list=[
                                 AgentStateDef('伊芙琳-燎火', AgentStateCheckWay.BACKGROUND_GRAY_RANGE_LENGTH,
                                               'evelyn_chevalier_1', lower_color=0, upper_color=30),
                                 AgentStateDef('伊芙琳-燎索点', AgentStateCheckWay.COLOR_RANGE_CONNECT,
                                               'evelyn_chevalier_2', lower_color=(70, 70, 70), upper_color=(255, 255, 255),
                                               connect_cnt=5)
                             ])

    SOLDIER_0_ANBY = Agent('soldier_0_anby', '零号安比', RareTypeEnum.S, AgentTypeEnum.ATTACK, DmgTypeEnum.ELECTRIC, ['soldier_0_anby'])

    PULCHRA = Agent('pulchra', '波可娜', RareTypeEnum.A, AgentTypeEnum.STUN, DmgTypeEnum.PHYSICAL, ['pulchra'],
                    state_list=[
                        AgentStateDef('波可娜-猎步', AgentStateCheckWay.COLOR_RANGE_CONNECT,'pulchra_hunter',
                                      lower_color=(200, 120, 30), upper_color=(255, 255, 255), connect_cnt=1)
                    ])

    TRIGGER = Agent('trigger', '扳机', RareTypeEnum.S, AgentTypeEnum.STUN, DmgTypeEnum.ELECTRIC, ['trigger'],
                    state_list=[
                        AgentStateDef('扳机-绝意', AgentStateCheckWay.FOREGROUND_COLOR_RANGE_LENGTH, 'trigger',
                                      lower_color=(0, 50, 0), upper_color=(255, 255, 255))
                    ])

    VIVIAN = Agent('vivian', '薇薇安', RareTypeEnum.S, AgentTypeEnum.ANOMALY, DmgTypeEnum.ETHER, ['vivian', 'vivian_iris_of_the_shore'],
                    state_list=[
                        AgentStateDef('薇薇安-飞羽', AgentStateCheckWay.COLOR_RANGE_CONNECT,
                                    'vivian_master_1', lower_color=(150, 110, 170), upper_color=(255, 255, 255),
                                    connect_cnt=5),
                        AgentStateDef('薇薇安-护羽', AgentStateCheckWay.COLOR_RANGE_CONNECT,
                                    'vivian_master_2', lower_color=(170, 170, 200), upper_color=(255, 255, 255),
                                    connect_cnt=5)
                    ])

    HUGO_VLAD = Agent('hugo_vlad', '雨果', RareTypeEnum.S, AgentTypeEnum.ATTACK, DmgTypeEnum.ICE, ['hugo_vlad'])

    YIXUAN = Agent('yixuan', '仪玄', RareTypeEnum.S, AgentTypeEnum.RUPTURE, DmgTypeEnum.ETHER, ['yixuan', 'yixuan_trails_of_ink'],
                   state_list=[
                       AgentStateDef('仪玄-玄墨值', AgentStateCheckWay.COLOR_RANGE_CONNECT,
                                     template_id='yixuan_auric_Ink',
                                     hsv_color=(20, 127, 255), hsv_color_diff=(15, 128, 50),
                                     connect_cnt=10, min_value_trigger_state=0),
                       AgentStateDef('仪玄-术法值全满', AgentStateCheckWay.COLOR_RANGE_EXIST,
                                     template_id='yixuan_technique',
                                     hsv_color=(30, 0, 245), hsv_color_diff=(15, 245, 255),
                                     connect_cnt=10, min_value_trigger_state=0),
                       AgentStateDef('仪玄-术法值', AgentStateCheckWay.FOREGROUND_COLOR_RANGE_LENGTH,
                                     template_id='yixuan_technique',
                                     hsv_color=(0, 255, 255), hsv_color_diff=(90, 220, 200),
                                     max_length=120)
                   ])

    PANYINHU = Agent('panyinhu', '潘引壶', RareTypeEnum.A, AgentTypeEnum.DEFENSE, DmgTypeEnum.PHYSICAL,
                     ['panyinhu', 'panyinhu_culinary_jewel'])

    JU_FUFU = Agent('ju_fufu', '橘福福', RareTypeEnum.S, AgentTypeEnum.STUN, DmgTypeEnum.FIRE, ['ju_fufu'],
                    state_list=[
                        AgentStateDef('威风', AgentStateCheckWay.FOREGROUND_COLOR_RANGE_LENGTH,
                                      template_id='ju_fufu',
                                      hsv_color=(248,164,67), hsv_color_diff=(100,100,30),
                                      max_length=200)
                    ])

    YUZUHA = Agent('yuzuha', '浮波柚叶', RareTypeEnum.S, AgentTypeEnum.SUPPORT, DmgTypeEnum.PHYSICAL, ['yuzuha', 'yuzuha_tanuki_in_broad_daylight'],
                    state_list=[
                        AgentStateDef('柚叶-甜度点', AgentStateCheckWay.COLOR_RANGE_CONNECT,
                                    'yuzuha', lower_color=(221, 107, 113), upper_color=(255, 255, 255),
                                    connect_cnt=6)
                    ])

    ALICE = Agent('alice', '爱丽丝', RareTypeEnum.S, AgentTypeEnum.ANOMALY, DmgTypeEnum.PHYSICAL, ['alice', 'alice_sea_of_thyme'],
                    state_list=[
                        AgentStateDef('爱丽丝-剑仪', AgentStateCheckWay.FOREGROUND_COLOR_RANGE_LENGTH,
                                      template_id='alice',
                                      hsv_color=(90,255,0), hsv_color_diff=(89,254,255),
                                      max_length=300)
                    ])

    SEED = Agent('seed', '席德', RareTypeEnum.S, AgentTypeEnum.ATTACK, DmgTypeEnum.ELECTRIC, ['seed'],
                    state_list=[
                        AgentStateDef('席德-钢能', AgentStateCheckWay.FOREGROUND_COLOR_RANGE_LENGTH,
                                      template_id='seed',
                                      hsv_color=(90,255,255), hsv_color_diff=(89,55,55),
                                      max_length=150)
                    ])

    ORPHIE = Agent('orphie', '奥菲丝', RareTypeEnum.S, AgentTypeEnum.ATTACK, DmgTypeEnum.FIRE, ['orphie'],
                    state_list=[
                        AgentStateDef('奥菲丝-蓄炎', AgentStateCheckWay.FOREGROUND_COLOR_RANGE_LENGTH,
                                      template_id='orphie',
                                      hsv_color=(90,255,255), hsv_color_diff=(89,255,55),
                                      max_length=125)
                    ])

    LUCIA = Agent('lucia', '卢西娅', RareTypeEnum.S, AgentTypeEnum.SUPPORT, DmgTypeEnum.ETHER, ['lucia'],
                    state_list=[
                        AgentStateDef('卢西娅-梦境值', AgentStateCheckWay.FOREGROUND_COLOR_RANGE_LENGTH,
                                      template_id='lucia',
                                      hsv_color=(133, 69, 255), hsv_color_diff=(17,97,0),
                                      max_length=100)
                    ])

    MANATO = Agent('manato', '真斗', RareTypeEnum.A, AgentTypeEnum.RUPTURE, DmgTypeEnum.FIRE, ['manato', 'manato_white_heart_silhouette'],
                        state_list=[
                            AgentStateDef('真斗-炽心', AgentStateCheckWay.FOREGROUND_COLOR_RANGE_LENGTH,
                                          template_id='manato',
                                          hsv_color=(20,255,255), hsv_color_diff=(15,255,55),
                                          max_length=100)
                        ])

    YIDHARI = Agent('yidhari', '伊德海莉', RareTypeEnum.S, AgentTypeEnum.RUPTURE, DmgTypeEnum.ICE, ['yidhari'],
                        state_list=[
                            AgentStateDef('伊德海莉-蓄力段数', AgentStateCheckWay.FOREGROUND_COLOR_RANGE_LENGTH,
                                    template_id='yidhari',
                                    hsv_color=(95, 100, 245), hsv_color_diff=(5, 125, 20),
                                    max_length=85)
                        ])

    DIALYN = Agent('dialyn', '琉音', RareTypeEnum.S, AgentTypeEnum.STUN, DmgTypeEnum.PHYSICAL, ['dialyn'],
                   state_list=[
                       AgentStateDef('琉音-客诉', AgentStateCheckWay.COLOR_RANGE_CONNECT,
                                     template_id='dialyn_cc',
                                    hsv_color=(0, 255, 255), hsv_color_diff=(90, 220, 200),
                                    connect_cnt=6),
                       AgentStateDef('琉音-好评', AgentStateCheckWay.FOREGROUND_COLOR_RANGE_LENGTH,
                                     template_id='dialyn_pr',
                                     hsv_color=(0, 255, 255), hsv_color_diff=(90, 220, 200),
                                     max_length=120)
                   ])

    BANYUE = Agent('banyue', '般岳', RareTypeEnum.S, AgentTypeEnum.RUPTURE, DmgTypeEnum.FIRE, ['banyue'],
                   state_list=[
                       AgentStateDef('般岳-嗔火', AgentStateCheckWay.FOREGROUND_COLOR_RANGE_LENGTH,
                                     template_id='banyue_1',
                                     hsv_color=(23, 136, 177), hsv_color_diff=(7, 153, 156),
                                     max_length=120),
                       AgentStateDef('般岳-山威', AgentStateCheckWay.COLOR_RANGE_CONNECT,
                                     template_id='banyue_2',
                                     hsv_color=(10, 102, 130), hsv_color_diff=(10, 205, 244),
                                     connect_cnt=5)
                   ])

    ZHAO = Agent('zhao', '照', RareTypeEnum.S, AgentTypeEnum.DEFENSE, DmgTypeEnum.ICE, ['zhao'],
                 state_list=[
                     AgentStateDef('照-霜寒值', AgentStateCheckWay.FOREGROUND_COLOR_RANGE_LENGTH,
                                   template_id='zhao',
                                   hsv_color=(60,255,255), hsv_color_diff=(50, 255, 255),
                                   max_length=100)
                 ])

    SUNNA = Agent(
        "sunna",
        "千夏",
        RareTypeEnum.S,
        AgentTypeEnum.SUPPORT,
        DmgTypeEnum.PHYSICAL,
        ["sunna", "sunna_afternoon_tea_break", "sunna_delusions_in_business"],
    )

    YESHUNGUANG = Agent(
        "yeshunguang",
        "叶瞬光",
        RareTypeEnum.S,
        AgentTypeEnum.ATTACK,
        DmgTypeEnum.PHYSICAL,
        ["yeshunguang", "yeshunguang_touch_of_dawnlight"],
        state_list=[
            AgentStateDef(
                "叶瞬光-明心境",
                AgentStateCheckWay.FOREGROUND_COLOR_RANGE_LENGTH,
                template_id="yeshunguang_mingxinjing",
                hsv_color=(113, 75, 255),
                hsv_color_diff=(10, 75, 50),
                max_length=120,
            ),
            AgentStateDef(
                "叶瞬光-常态",
                AgentStateCheckWay.TEMPLATE_FOUND,
                template_id="yeshunguang_normal",
                template_threshold=0.7,
            ),
            AgentStateDef(
                "叶瞬光-青溟剑势-红",
                AgentStateCheckWay.COLOR_RANGE_CONNECT,
                template_id="yeshunguang_qingming",
                hsv_color=(0, 0, 255),
                hsv_color_diff=(10, 10, 10),
                connect_cnt=2,
            ),
            AgentStateDef(
                "叶瞬光-青溟剑势-白",
                AgentStateCheckWay.COLOR_RANGE_CONNECT,
                template_id="yeshunguang_qingming_ex",
                hsv_color=(0, 0, 255),
                hsv_color_diff=(0, 0, 0),
                connect_cnt=10,
            ),
        ],
    )

    ARIA = Agent('aria', '爱芮', RareTypeEnum.S, AgentTypeEnum.ANOMALY, DmgTypeEnum.ETHER, ['aria', 'aria_discordant_note', 'aria_cuteness_loading'],
                 state_list=[AgentStateDef('爱芮-应援能量', AgentStateCheckWay.COLOR_RANGE_CONNECT,
                                           template_id='aria_cheer_energy',
                                           hsv_color=(90, 255, 255), hsv_color_diff=(90, 200, 100),
                                           connect_cnt=2)])

    NANGONGYU = Agent('nangongyu', '南宫羽', RareTypeEnum.S, AgentTypeEnum.STUN, DmgTypeEnum.ETHER, ['nangongyu', 'nangongyu_muse', 'nangongyu_heartfelt_support'],
                      state_list=[
                          AgentStateDef('南宫羽-重拍', AgentStateCheckWay.FOREGROUND_COLOR_RANGE_LENGTH,
                                        template_id='nangongyu',
                                        hsv_color=(0, 255, 255), hsv_color_diff=(90, 220, 200),
                                        max_length=100)
                      ])

    CISSIA = Agent('cissia', '希希芙', RareTypeEnum.S, AgentTypeEnum.ATTACK, DmgTypeEnum.ELECTRIC, ['cissia'],
                   state_list=[])

    PROMEIA = Agent('promeia', '普罗米娅', RareTypeEnum.S, AgentTypeEnum.ANOMALY, DmgTypeEnum.ICE, ['promeia'],
                    state_list=[AgentStateDef('普罗米娅-霜刑', AgentStateCheckWay.COLOR_RANGE_CONNECT, 'promeia_ss',
                                              hsv_color=(0,255,255), hsv_color_diff=(90, 255, 50), connect_cnt=2)])

    VELINA = Agent('velina', '维琳娜', RareTypeEnum.S, AgentTypeEnum.ANOMALY, DmgTypeEnum.WIND, ['velina', 'velina_shade_of_leisure'],
                    state_list=[AgentStateDef('维琳娜-风华', AgentStateCheckWay.FOREGROUND_COLOR_RANGE_LENGTH, 'velina',
                                        hsv_color=(0, 255, 255), hsv_color_diff=(90, 220, 200),
                                        max_length=135)
                      ])

    PYROIS_WISE = Agent('pyrois_wise', '佩洛伊斯', RareTypeEnum.S, AgentTypeEnum.ATTACK, DmgTypeEnum.ETHER,
                        ['pyrois_wise'],
                        state_list=[AgentStateDef('佩洛伊斯-日珥', AgentStateCheckWay.FOREGROUND_COLOR_RANGE_LENGTH,
                                                  template_id='pyrois_wise',
                                                  hsv_color=(0, 255, 255), hsv_color_diff=(90, 220, 200),
                                                  max_length=60)])

    STARLIGHT_BILLY_KID = Agent('starlight_billy_kid', '星辉比利', RareTypeEnum.S, AgentTypeEnum.ATTACK, DmgTypeEnum.PHYSICAL,
                                ['starlight_billy_kid'],
                                state_list=[AgentStateDef('星辉比利-决心', AgentStateCheckWay.FOREGROUND_COLOR_RANGE_LENGTH,
                                                          template_id='starlight_billy_kid',
                                                          hsv_color=(0, 255, 255), hsv_color_diff=(90, 220, 200),
                                                          max_length=120)])

    NORMA = Agent('norma', '诺姆', RareTypeEnum.S, AgentTypeEnum.STUN, DmgTypeEnum.FIRE, ['norma'],
                  state_list=[AgentStateDef('诺姆-预热', AgentStateCheckWay.FOREGROUND_COLOR_RANGE_LENGTH,
                                            template_id='norma',
                                            hsv_color=(0, 255, 255), hsv_color_diff=(90, 220, 200),
                                            max_length=100)])

    REMIELLE = Agent(
        'remielle',
        '蕾米埃尔',
        RareTypeEnum.S,
        AgentTypeEnum.ANOMALY,
        DmgTypeEnum.LUMIFLUX,
        ['remielle', 'remielle_dark', 'remielle_dark_veil', 'remielle_seashade'],
        state_list=[
            AgentStateDef(
                '蕾米埃尔-浮晖',
                AgentStateCheckWay.FOREGROUND_COLOR_RANGE_LENGTH,
                template_id='remielle_floating_radiance',
                hsv_color=(143, 140, 174),
                hsv_color_diff=(7, 37, 81),
                max_length=100,
            ),
            AgentStateDef(
                '蕾米埃尔-虚曜',
                AgentStateCheckWay.COLOR_RANGE_CONNECT,
                template_id='remielle_voidflare',
                hsv_color=(150, 73, 222),
                hsv_color_diff=(1, 62, 34),
                connect_cnt=1,
            ),
        ],
    )

    SIGRID = Agent('sigrid', '希格莉德', RareTypeEnum.S, AgentTypeEnum.ATTACK, DmgTypeEnum.ICE,
                   ['sigrid', 'sigrid_majestic_wavechaser'],
                   state_list=[AgentStateDef('希格莉德-巡空枪势', AgentStateCheckWay.COLOR_RANGE_EXIST,
                                             template_id='sigrid_sky_patrol',
                                             hsv_color=(90, 255, 255), hsv_color_diff=(90, 200, 100),
                                             connect_cnt=1)])

    CLARET = Agent('claret', '克拉蕾', RareTypeEnum.S, AgentTypeEnum.ARMORER, DmgTypeEnum.ELECTRIC, ['claret'],
                   state_list=[
                       AgentStateDef('克拉蕾-猩红铭刻', AgentStateCheckWay.FOREGROUND_COLOR_RANGE_LENGTH,
                                     template_id='claret',
                                     lower_color=(150, 0, 0), upper_color=(255, 90, 50),
                                     max_length=100, min_value_trigger_state=5),
                   ])

    ROXY = Agent('roxy', '洛克茜', RareTypeEnum.S, AgentTypeEnum.STUN, DmgTypeEnum.WIND, ['roxy'])

    PHOENIX = Agent('phoenix', '菲欧妮', RareTypeEnum.S, AgentTypeEnum.ANOMALY, DmgTypeEnum.FIRE, ['phoenix', 'phoenix_daydream_complex', 'phoenix_the_illness_called_life'],
                    state_list=[AgentStateDef('菲欧妮-燔焰', AgentStateCheckWay.FOREGROUND_COLOR_RANGE_LENGTH,
                                              template_id='phoenix',
                                              hsv_color=(4, 128, 255), hsv_color_diff=(9, 128, 55),
                                              max_length=120),
                                AgentStateDef('菲欧妮-升变', AgentStateCheckWay.COLOR_RANGE_CONNECT,
                                              template_id='phoenix_pp',
                                              hsv_color=(10, 128, 255), hsv_color_diff=(10, 128, 20),
                                              connect_cnt=4)])

    SEVERIAN = Agent('severian', '赛维里安', RareTypeEnum.S, AgentTypeEnum.ATTACK, DmgTypeEnum.WIND,
                     ['severian', 'severianskin'],
                     state_list=[AgentStateDef('赛维里安-流息', AgentStateCheckWay.FOREGROUND_COLOR_RANGE_LENGTH,
                                               template_id='severian',
                                               hsv_color=(19, 125, 220), hsv_color_diff=(6, 50, 30),
                                               max_length=150)])

    SUNBRINGER = Agent('sunbringer', '挽昼', RareTypeEnum.S, AgentTypeEnum.ARMORER, DmgTypeEnum.LIAOYUAN,
                       ['sunbringer_eldreda', 'sunbringer_lindverne', 'sunbringer_dracaene',
                        'sunbringer_eldreda_moonlit_promenade', 'sunbringer_lindverne_moonlit_promenade',
                        'sunbringer_dracaene_moonlit_promenade'],
                       state_list=[
                           AgentStateDef('挽昼-怨火', AgentStateCheckWay.FOREGROUND_COLOR_RANGE_LENGTH,
                                         template_id='sunbringer_rage',
                                         hsv_color=(100, 255, 255), hsv_color_diff=(30, 120, 120),
                                         max_length=100),
                           AgentStateDef('挽昼-残痕', AgentStateCheckWay.COLOR_RANGE_CONNECT,
                                         template_id='sunbringer_scar',
                                         hsv_color=(179, 255, 255), hsv_color_diff=(30, 120, 50),
                                         connect_cnt=5, min_value_trigger_state=0)
                       ])

    ROBIN = Agent('robin', '知更鸟', RareTypeEnum.S, AgentTypeEnum.DEFENSE, DmgTypeEnum.ETHER,
                  ['robin', 'robin_cosmic_beat'],
                  state_list=[
                      AgentStateDef('知更鸟-星耀值', AgentStateCheckWay.FOREGROUND_COLOR_RANGE_LENGTH,
                                    template_id='robin_star',
                                    # 条亮起时低值是近白的低饱和像素（S 18~29, V 126~174）、高值是满亮蓝紫
                                    # （S 101~176, V 244~255），故 S 不设限、V 下限取 120；暗底只有 V 40~43，
                                    # H 下限 60 用来排掉条右端的红色标记（H≈10）。
                                    hsv_color=(95, 100, 190), hsv_color_diff=(35, 155, 70),
                                    max_length=160)
                  ])

    KAFKA = Agent('kafka', '卡芙卡', RareTypeEnum.S, AgentTypeEnum.ANOMALY, DmgTypeEnum.ELECTRIC, ['kafka'],
                  state_list=[AgentStateDef('卡芙卡-即兴宣奏', AgentStateCheckWay.FOREGROUND_COLOR_RANGE_LENGTH,
                                            template_id='kafka',
                                            # 条内紫色渐变 H 134~143 / S 107~161 / V 213~243，满条转粉 H 162~164 / S 61~156 / V 250~255；
                                            # 90 点探针 H 161~164 / S 92~99 / V 119~184、空槽 V=27，V 下限 220 都排掉
                                            hsv_color=(149, 105, 255), hsv_color_diff=(15, 60, 35),
                                            max_length=120)])
