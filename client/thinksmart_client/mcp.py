"""Device tools the hub's models may call (MCP over the xiaozhi channel): speaker volume, sleep hours,
screen brightness, closing a photo slideshow, countdowns / alarms / reminders and their volume.

For alarms the model passes what the user meant (a duration, or a clock time with a date, a repeat
rule, what it is about); the device works out the time point and answers with it for the model to
repeat (alarms.py).

Also the self.home.* Mijia tools (mijia/tools.py) and self.screen.show_card: rich
content (a recipe, a list, a table, pictures) shown as a message in the conversation while the
reply itself stays one short spoken sentence."""
import asyncio
import json
import logging
import re
import time

from . import quiet, study
from .mijia import tools as home_tools

log = logging.getLogger(__name__)

TOOLS = [
    {
        'name': 'self.audio_speaker.set_volume',
        'description': '设置设备扬声器的音量。用户说「声音大一点」「音量调到 50」这类话时调用；'
                       '相对调整时先用 get_volume 读当前音量。',
        'inputSchema': {'type': 'object',
                        'properties': {'volume': {'type': 'integer', 'minimum': 0, 'maximum': 100}},
                        'required': ['volume']},
    },
    {
        'name': 'self.audio_speaker.get_volume',
        'description': '读取设备扬声器当前的音量（0-100）。',
        'inputSchema': {'type': 'object', 'properties': {}},
    },
    {
        'name': 'self.sleep_mode.set',
        'description': '设置设备的睡眠时段：时段内后台任务做完的汇报不主动念，只在屏幕上提示，'
                       '等用户点一下或唤醒再念；屏幕调暗；唤醒和对话照常，音量不变。'
                       '用户说「晚上十点到早上七点别念了」时 enabled=true, start="22:00", end="07:00"；'
                       '说「关掉睡眠模式」时 enabled=false。时间用 24 小时制 HH:MM，可以跨午夜；只改开关时不用传时间。',
        'inputSchema': {'type': 'object',
                        'properties': {'enabled': {'type': 'boolean'},
                                       'start': {'type': 'string', 'description': '开始时间 HH:MM'},
                                       'end': {'type': 'string', 'description': '结束时间 HH:MM'}},
                        'required': ['enabled']},
    },
    {
        'name': 'self.sleep_mode.get',
        'description': '读取睡眠时段的设置，以及现在是否在睡眠时段内。',
        'inputSchema': {'type': 'object', 'properties': {}},
    },
    {
        'name': 'self.screen.set_brightness',
        'description': '调节设备屏幕亮度，两个参数只传一个。亮度 0-100：0 是最暗（仍看得清），100 最亮。'
                       '「屏幕亮一点」change=20，「暗一点」change=-20（「再亮一点」同样传 change，不用先读）；'
                       '「调到最亮」brightness=100，「调到最暗」brightness=0，「亮度调到 60」brightness=60。'
                       '设备没有自动亮度。调过之后一直保持；睡眠时段屏幕会自动调暗，时段内调的亮度用到这次时段结束。',
        'inputSchema': {'type': 'object',
                        'properties': {'brightness': {'type': 'integer', 'minimum': 0, 'maximum': 100},
                                       'change': {'type': 'integer', 'minimum': -100, 'maximum': 100,
                                                  'description': '在当前亮度上加减'}}},
    },
    {
        'name': 'self.screen.get_brightness',
        'description': '读取屏幕亮度：level 当前亮度 0-100，dimmed 是否因睡眠时段调暗。',
        'inputSchema': {'type': 'object', 'properties': {}},
    },
    {
        'name': 'self.device.performance',
        'description': '用户问小麦这台设备自己的状态时调用：「设备温度多少」「性能怎么样」「CPU 占多少」「内存够不够」「怎么这么烫」「是不是卡了」。'
                       '会在屏幕上打开性能页，并返回一句话（CPU、最热温度、内存）。直接念返回的那句，不要编数字。',
        'inputSchema': {'type': 'object', 'properties': {}},
    },
    {
        'name': 'self.screen.close_photos',
        'description': '关掉屏幕上正在轮播的照片，回到对话界面。用户说「关掉照片」「不看了」「把照片关了」时调用。'
                       '照片是设备上别的程序放上去的，这个工具只能关，不能打开或找照片。',
        'inputSchema': {'type': 'object', 'properties': {}},
    },
    {
        'name': 'self.alarm.create',
        'description': '新建倒计时、闹钟或提醒，设备到点响铃。只传用户的意思，具体几点由设备算好返回，'
                       '你照返回的 when（和 repeat）跟用户复述一遍，例如「好的，明天早上 7 点叫你」。\n'
                       'kind：「倒计时 5 分钟」「计时 3 分钟」是 timer；「明早 7 点叫我」「定个 6 点半的闹钟」是 alarm；'
                       '「10 分钟后提醒我晾衣服」「下午 3 点提醒我开会」是 reminder（到点念 say）。\n'
                       '时间二选一：多久以后传 hours/minutes/seconds（「一个半小时后」hours=1, minutes=30）；'
                       '某个钟点传 time（24 小时制 HH:MM，「早上 7 点」07:00、「晚上 7 点」19:00），'
                       '是哪天用 days_from_today（今天 0、明天 1、后天 2）或 date（YYYY-MM-DD），都不传就是最近的那个钟点。'
                       '用户没说早上还是晚上、又猜不出时先问清楚。\n'
                       '循环用 repeat：daily 每天；workdays 工作日（按国家放假安排：法定假日不响，调休上班的周末响）；'
                       'weekly 每周几，配 weekdays（1 是周一……7 是周日，可多选）；monthly 每月几号，配 month_day'
                       '（这个月没有这一天时在当月最后一天响）。循环的必须传 time，不传日期。\n'
                       'label 是屏幕上显示的简短内容（「晾衣服」「开会」），没说就不传；'
                       'say 是提醒到点念的一句话（「该晾衣服了」），只用于 reminder，不传就念「提醒你，<label>」。',
        'inputSchema': {'type': 'object',
                        'properties': {'kind': {'type': 'string', 'enum': ['timer', 'alarm', 'reminder']},
                                       'hours': {'type': 'number'}, 'minutes': {'type': 'number'},
                                       'seconds': {'type': 'number'},
                                       'time': {'type': 'string', 'description': 'HH:MM，24 小时制'},
                                       'days_from_today': {'type': 'integer', 'minimum': 0},
                                       'date': {'type': 'string', 'description': 'YYYY-MM-DD'},
                                       'repeat': {'type': 'string', 'enum': ['daily', 'workdays', 'weekly', 'monthly']},
                                       'weekdays': {'type': 'array', 'items': {'type': 'integer', 'minimum': 1, 'maximum': 7}},
                                       'month_day': {'type': 'integer', 'minimum': 1, 'maximum': 31},
                                       'label': {'type': 'string'}, 'say': {'type': 'string'}},
                        'required': ['kind']},
    },
    {
        'name': 'self.alarm.list',
        'description': '列出设备上还没响的倒计时、闹钟和提醒（「我有哪些闹钟」「明天几点叫我」），'
                       '每条有 id、type、when（下次响的时间）、in（还有多久）、repeat、label；还有最近错过的条数。'
                       '取消某一条前先用它找到 id。',
        'inputSchema': {'type': 'object',
                        'properties': {'kind': {'type': 'string', 'enum': ['timer', 'alarm', 'reminder'],
                                                'description': '只看这一种，不传就全部'}}},
    },
    {
        'name': 'self.alarm.cancel',
        'description': '取消倒计时、闹钟或提醒：传 id（先用 self.alarm.list 找到）；用户明确说「全部取消」时传 all=true，'
                       '可以配 kind 只取消这一种。用户说的那条不确定是哪个时先问清楚，不要猜。正在响的也能取消。',
        'inputSchema': {'type': 'object',
                        'properties': {'id': {'type': 'integer'}, 'all': {'type': 'boolean'},
                                       'kind': {'type': 'string', 'enum': ['timer', 'alarm', 'reminder']}}},
    },
    {
        'name': 'self.alarm.snooze',
        'description': '再睡一会儿：用户叫停刚响的闹钟后说「再睡 10 分钟」「过 5 分钟再叫我」时调用，'
                       '让正在响或 15 分钟内响过的那一条过 minutes 分钟（默认 10）再响一次，内容和循环都不变。'
                       '返回 success=false 表示没有这样的一条，这时问用户要不要设一个几分钟后的闹钟。',
        'inputSchema': {'type': 'object',
                        'properties': {'minutes': {'type': 'integer', 'minimum': 1, 'maximum': 60}}},
    },
    {
        'name': 'self.alarm.set_volume',
        'description': '设置闹钟音量（倒计时、闹钟、提醒响铃的音量，和平时的设备音量分开），两个参数只传一个：'
                       '「闹钟声音大一点」change=10，「闹钟音量调到 80」volume=80。平时说话的音量用 self.audio_speaker.set_volume。',
        'inputSchema': {'type': 'object',
                        'properties': {'volume': {'type': 'integer', 'minimum': 0, 'maximum': 100},
                                       'change': {'type': 'integer', 'minimum': -100, 'maximum': 100}}},
    },
    {
        'name': 'self.alarm.get_volume',
        'description': '读取闹钟音量（0-100）。',
        'inputSchema': {'type': 'object', 'properties': {}},
    },
]

WAKE_TOOLS = [
    {
        'name': 'self.wake_word.update',
        'description': '查看或修改设备的唤醒词（叫醒设备说的词，如「小麦小麦」）。'
                       '「现在有哪些唤醒词」action=list；「唤醒词加一个小天小天」action=add, word="小天小天"；'
                       '「把哈喽小麦删掉」action=remove, word="哈喽小麦"；「唤醒词恢复默认」action=reset。'
                       'word 只写中文的词本身，不带引号和标点；至少三个字，四个字最好。改完马上生效。'
                       '返回 success=false 时把 reason 告诉用户；有 warning 也提一句。'
                       '这里只改唤醒词，不改设备自称的名字。',
        'inputSchema': {'type': 'object',
                        'properties': {'action': {'type': 'string', 'enum': ['list', 'add', 'remove', 'reset']},
                                       'word': {'type': 'string', 'description': '要加或删的唤醒词（中文）'}},
                        'required': ['action']},
    },
]

CARD_TOOLS = [
    {
        'name': 'self.screen.show_card',
        'description': '把适合看的内容做成一条图文消息，显示在屏幕的对话里：菜谱、做法步骤、清单、对比表格、行程、'
                       '有图片的介绍。完整内容放进 markdown，嘴上只说一句简短的话（如「菜谱放在屏幕上了，一共 5 步」），'
                       '不要把内容念出来。markdown 支持标题、有序/无序列表、表格、粗体、引用；'
                       'images 放图片的 https 链接（只放你确定存在的链接，没有就不传）。',
        'inputSchema': {'type': 'object',
                        'properties': {'title': {'type': 'string'},
                                       'markdown': {'type': 'string'},
                                       'images': {'type': 'array', 'items': {'type': 'string'}}},
                        'required': ['title', 'markdown']},
    },
]
QUIET_TOOLS = [   # 静音和勿扰（quiet.py，设计画布第 81 块）
    {
        'name': 'self.quiet.set',
        'description': '静音和勿扰。静音：现在就不出声，回答只在屏幕上显示文字；勿扰：一段时间里不主动打扰'
                       '（播报推后、提醒和告警只记在首页、对讲只亮屏），用户叫它照常回答。闹钟默认照响。'
                       '「静音」mute=true；「取消静音」mute=false；「勿扰一小时」dnd=60；「勿扰到明天早上」dnd="morning"；'
                       '「一直勿扰」dnd="forever"；「关掉勿扰」dnd="off"；「勿扰的时候闹钟也别响」alarms=false。'
                       '只查看现在的状态就什么都不传。返回 success=false 时把 reason 告诉用户（比如静音锁住了要在屏幕上点）。'
                       '这不是调音量：调音量用 self.audio_speaker.set_volume。',
        'inputSchema': {'type': 'object',
                        'properties': {'mute': {'type': 'boolean'},
                                       'dnd': {'description': '分钟数（1-1440），或 "morning"、"forever"、"off"',
                                               'anyOf': [{'type': 'integer', 'minimum': 1, 'maximum': 1440},
                                                         {'type': 'string', 'enum': ['morning', 'forever', 'off']}]},
                                       'alarms': {'type': 'boolean', 'description': '静音、勿扰时闹钟照不照响'}}},
    },
]

DOOR_TOOLS = [   # 门口来人（door.py，设计画布第 86 块）
    {
        'name': 'self.door.show',
        'description': '在屏幕上打开门口摄像头的画面（Home Assistant 里的门口摄像头）。「看看门口」「门口是谁」「门口有人吗」'
                       '「谁在按门铃」时调用。成功时直接回答「门口的画面在屏幕上」，不要猜门口是谁；返回 success=false 时把 reason 告诉用户。'
                       '不能开门锁。',
        'inputSchema': {'type': 'object', 'properties': {}},
    },
]

BROADCAST_TOOLS = [
    {
        'name': 'self.broadcast.update',
        'description': '定时播报（到点设备自己播，可以有好几条，早上、晚上、任何时间都行）。每条有时间、哪几天、播什么：'
                       'weather 天气、reminders 闹钟和提醒、lists 待办和清单、news 新闻三条、say 一句自己写的话（放在 say_text）。'
                       '下午两点以后的播报讲明天。'
                       '「每天晚上九点播报明天的天气和待办」action="add", time="21:00", days="daily", what=["weather","lists"]；'
                       '「工作日早上七点半播天气和提醒」action="add", time="07:30", days="workdays", what=["weather","reminders"]；'
                       '「周五下午五点半提醒我周末要带孩子上课」action="add", time="17:30", weekdays=[5], what=["say"], say_text="周末要带孩子去上课外班"；'
                       '「把九点那个播报关了」action="off", time="21:00"；「打开」action="on"；「删掉早上那个」action="remove", time="07:30"；'
                       '「改到八点」action="change", time 原来的, new_time="08:00"；「播报都关了」action="all_off"。'
                       '只查看就 action="list"。改完用一句话复述 text。',
        'inputSchema': {'type': 'object',
                        'properties': {'action': {'type': 'string', 'enum': ['list', 'add', 'change', 'on', 'off', 'remove', 'all_on', 'all_off']},
                                       'time': {'type': 'string', 'description': '24 小时制 HH:MM：新的那条的时间，或者要改的那条现在的时间'},
                                       'new_time': {'type': 'string', 'description': 'change 时的新时间 HH:MM'},
                                       'days': {'type': 'string', 'enum': ['daily', 'workdays', 'weekend']},
                                       'weekdays': {'type': 'array', 'items': {'type': 'integer', 'minimum': 1, 'maximum': 7},
                                                    'description': '只在星期几（1 是周一，7 是周日）；和 days 二选一'},
                                       'what': {'type': 'array', 'items': {'type': 'string', 'enum': ['weather', 'reminders', 'lists', 'news', 'say']}},
                                       'say_text': {'type': 'string', 'description': 'what 里有 say 时念的那句话'}},
                        'required': ['action']},
    },
    {
        'name': 'self.location.set_home',
        'description': '设置住宅地址（设备所在地）：问天气没说地点时就查这里，天气播报也播这里。'
                       '用户说「住宅地址改成杭州西湖区」「我家在浦东新区」「我搬到苏州了」时调用，place 写用户说的地名。'
                       '只查看现在的地址时不传 place。返回 success=false 时把 reason 告诉用户。',
        'inputSchema': {'type': 'object',
                        'properties': {'place': {'type': 'string', 'description': '地名，国内写省市区，如 杭州市西湖区；国外写英文名'}}},
    },
]
PHOTO_TOOLS = [
    {
        'name': 'self.photo.ask',
        'description': '用户想让你看一样东西时调用：「帮我看下这是什么」「这个字怎么读」「看看这道题」「这个能吃吗」。'
                       '每次都要调用、重新拍一张：之前拍过的照片（哪怕刚拍过、拍得不清楚）不能拿来回答这一次。'
                       '有机身摄像头时屏幕上出现摄像头画面，倒数后自动拍；没有时出现二维码，用手机扫码拍。看完后答案会自动送回对话。'
                       'question 写用户想问的（没说就写「这是什么」）。调用后只说工具返回的那一句，'
                       '不要猜照片内容。返回 success=false 时把 reason 告诉用户。',
        'inputSchema': {'type': 'object', 'properties': {'question': {'type': 'string'}}},
    },
    {
        'name': 'self.photo.cancel',
        'description': '用户说「不拍了」「算了」时，关掉屏幕上等手机拍照的二维码。',
        'inputSchema': {'type': 'object', 'properties': {}},
    },
]
LOOKS_TOOLS = [
    {
        'name': 'self.appearance.set',
        'description': '换设备首页的主题、布局或对话形象。主题：星夜（默认深蓝）、晨光（浅色）、薰衣草（浅紫）、森林（深绿）、童趣（粉蓝）、'
                       '纯黑（最暗）、跟着时间（白天晨光、晚上星夜）。形象：光球（默认），或形象库里的角色，按用户说的名字原样传，'
                       '例如「换成星星人」avatar="星星人"、「换成 LABUBU 春节的」avatar="LABUBU 春节"、「换成 Claude 的形象」avatar="Claude"；'
                       '有好几款对得上时会返回候选，念给用户挑。「换成宝宝的形象」这类用照片生成的，传 avatar="photo"（用最新生成的那个）。'
                       '「换回光球」avatar="光球"；「换个亮一点的主题」theme="晨光"。布局 layout：对话（光球和对话记录）、'
                       '仪表盘（一屏看天气、待办、米家设备、场景；「换成仪表盘」layout="仪表盘"）。只查看就什么都不传。',
        'inputSchema': {'type': 'object',
                        'properties': {'theme': {'type': 'string'}, 'avatar': {'type': 'string'}, 'layout': {'type': 'string'}}},
    },
]
KIDS_TOOLS = [
    {
        'name': 'self.kids_mode.get',
        'description': '查看儿童模式：开没开、孩子几岁、每天最多聊多久、今天聊了多久、几点以后不陪聊。'
                       '用户说「打开儿童模式」时带 enable=true 打开。关掉儿童模式只能在设置页（防止孩子自己关），'
                       '有人说「关掉儿童模式」时告诉他去设置页关。',
        'inputSchema': {'type': 'object', 'properties': {'enable': {'type': 'boolean'}}},
    },
]
COOK_TOOLS = [
    {
        'name': 'self.cooking.start',
        'description': '进入做菜模式：把屏幕上最新那张有编号步骤的菜谱卡片一步一屏显示、一步一步念。用户说「开始做菜」'
                       '「一步一步教我做」时调用（先用 self.screen.show_card 给出带编号步骤的菜谱）。进入后用户直接说'
                       '「下一步」「上一步」「再说一遍」「开始计时」「退出做菜」就行，不用叫醒；调用后只说一句「好，我们开始」。',
        'inputSchema': {'type': 'object', 'properties': {}},
    },
]
DAILY_TOOLS = [
    {
        'name': 'self.scene.save',
        'description': '保存一个场景口令：用户说「以后我说『我出门了』，就把灯和空调都关了，再说一下天气」时调用，'
                       'name="我出门了"，steps 用一句话写清楚要做的事（「关掉所有灯和空调，播报今天的天气」）。同名的会覆盖。',
        'inputSchema': {'type': 'object', 'properties': {'name': {'type': 'string'}, 'steps': {'type': 'string'}},
                        'required': ['name', 'steps']},
    },
    {
        'name': 'self.scene.run',
        'description': '用户说的话正好是一个已保存的场景口令（如「我出门了」「我睡了」）时先调用它，拿到这个场景的步骤后，'
                       '用你已有的工具一步一步做完（米家 self.home.control、助眠声 self.media.play、天气 get_weather 等），'
                       '最后用一句话说做了什么。name 传用户说的口令。也可以 action="list" 查看所有场景、action="delete" 删除。',
        'inputSchema': {'type': 'object', 'properties': {'name': {'type': 'string'},
                                                        'action': {'type': 'string', 'enum': ['run', 'list', 'delete']}}},
    },
    {
        'name': 'self.message.leave',
        'description': '给家里人留言：「给爸爸留言：晚上不回来吃饭」to="爸爸"，text="晚上不回来吃饭"，知道是谁留的就写 sender。'
                       '留言显示在首页的便签上，点一下会念出来。「有我的留言吗」「有什么留言」时用 action="list" 查看（可带 to 过滤），'
                       '念给用户听；用户说「知道了」后用 action="done" 和 id 划掉。',
        'inputSchema': {'type': 'object', 'properties': {'action': {'type': 'string', 'enum': ['leave', 'list', 'done']},
                                                        'to': {'type': 'string'}, 'text': {'type': 'string'},
                                                        'sender': {'type': 'string'}, 'id': {'type': 'string'}}},
    },
    {
        'name': 'self.list.update',
        'description': '购物清单、待办等清单（设计画布第 76 块）。「把酱油和鸡蛋加到购物清单」op="add", name="购物清单", items=["酱油","鸡蛋"]；'
                       '「酱油买了」「物业费交了」op="check"；「把鸡蛋删了」op="remove"；「购物清单里有什么」「我有什么待办」op="show"；'
                       '「清掉买过的」op="clear_done"；新建清单 op="create_list"（scope="family" 全家都看得到，"device" 只在这台，默认只在这台）。'
                       '购物清单是全家共用的；待办、工作上的事是这台自己的（name="待办"）。'
                       '带时间、重复、提醒的：「每月 15 号上午九点提醒我交物业费」op="add", name="待办", items=["交物业费"], time="09:00", '
                       'repeat={freq:"monthly", monthday:15}, remind="ring"；「周五前交报告」due="YYYY-MM-DD"；「提前一天提醒」before=[1440]（分钟，可多个，0=准时）。'
                       '给已有的一项加时间：op="schedule"，字段同上。repeat：freq=daily|workdays|weekly|monthly|yearly|lunar，interval=每几（每两周=2），'
                       'weekly 用 days=[1-7]（1=周一），monthly 用 monthday（-1=最后一天）或 nth=[第几个(-1=最后一个), 周几]，yearly/lunar 用 month、day'
                       '（生日、节日按农历用 lunar），结束 until="YYYY-MM-DD" 或 count=次数。remind：ring 到点在设备上响铃，show 只在首页显示。'
                       '日期一律换算成 YYYY-MM-DD 再传；说之前先确认一遍你理解的时间和重复。',
        'inputSchema': {'type': 'object', 'properties': {
            'op': {'type': 'string', 'enum': ['add', 'remove', 'check', 'show', 'clear_done', 'schedule', 'create_list']},
            'name': {'type': 'string'}, 'items': {'type': 'array', 'items': {'type': 'string'}},
            'scope': {'type': 'string', 'enum': ['family', 'device']},
            'due': {'type': 'string', 'description': 'YYYY-MM-DD'}, 'time': {'type': 'string', 'description': 'HH:MM'},
            'repeat': {'type': 'object', 'properties': {
                'freq': {'type': 'string', 'enum': ['daily', 'workdays', 'weekly', 'monthly', 'yearly', 'lunar']},
                'interval': {'type': 'integer'}, 'days': {'type': 'array', 'items': {'type': 'integer'}}, 'monthday': {'type': 'integer'},
                'nth': {'type': 'array', 'items': {'type': 'integer'}}, 'month': {'type': 'integer'}, 'day': {'type': 'integer'},
                'until': {'type': 'string'}, 'count': {'type': 'integer'}}},
            'remind': {'type': 'string', 'enum': ['none', 'show', 'ring']},
            'before': {'type': 'array', 'items': {'type': 'integer'}}},
                        'required': ['op']},
    },
    {
        'name': 'self.airplay.stop_mirror',
        'description': '手机正往这台设备投屏（AirPlay 屏幕镜像）时，用户说「停止投屏」「不投了」「关掉投屏」：断开投屏，回到原来的页面。'
                       '没在投屏时如实说。调用后只说一句「好，停了」。',
        'inputSchema': {'type': 'object', 'properties': {}},
    },
    {
        'name': 'self.media.play',
        'description': '在设备上放网络电台或助眠声（说话时自动变小，闹钟响时静音）。电台：比如中国之声、经济之声、东方广播（上海）、'
                       '第一财经广播，还有家里在网关后台加的台，kind="radio", name=用户说的台名（不认识会返回能放的有哪些）。助眠声：雨声、海浪、风扇、白噪音、粉红噪音、褐噪音、鸟叫，'
                       'kind="sound", name=声音名, minutes=多久后停（默认 30，0 表示一直放）。「停」「别放了」用 action="stop"。'
                       '调用后只说一句「好，开始放…」。没有的电台如实说有哪些。',
        'inputSchema': {'type': 'object', 'properties': {'action': {'type': 'string', 'enum': ['play', 'stop']},
                                                        'kind': {'type': 'string', 'enum': ['radio', 'sound']},
                                                        'name': {'type': 'string'}, 'minutes': {'type': 'number'}}},
    },
    {
        'name': 'self.music.play',
        'description': '放家里 NAS 上的歌、故事、英语、动画、菜谱视频（媒体按用途分区：儿童区有儿歌、睡前故事、英语启蒙、动画，大人区有音乐、英语学习、菜谱，'
                       '家里还可能自己加了别的分区）。音频走后台声道，视频在屏幕上放；说话时自动变小，放的时候照样能对话。'
                       '「放儿歌」「放英语」「看动画片」「讲个睡前故事」action="play", section=用户说的分区名；按顺序的分区（英语、动画）会从这个人上次的地方接着放，'
                       '「放英语第三课」「看动画第 2 集」加 lesson=3；「放两只老虎」「我想听晴天」「周杰伦的歌」query=名字（模糊匹配）；'
                       '「看红烧肉的视频」「看小猪佩奇」query=名字, video=true；「随便放点歌」tag="any"；「放儿歌，二十分钟后停」加 minutes=20；'
                       '正在放时「半小时后停」action="timer", minutes=30（0 取消定时）。做菜时「看视频」action="cook_video"。'
                       '「下一首/下一集」next，「上一首」prev，「暂停」pause，「继续」resume，「停」stop，「现在放的是什么」status；'
                       '「单曲循环」action="mode", mode="one"，「列表循环」mode="loop"，「随机播放」mode="shuffle"。'
                       '孩子在说、或者开着儿童模式时只会从儿童区找，找不到如实说。调用后照着返回的 response 说一句就行。电台和助眠声用 self.media.play。',
        'inputSchema': {'type': 'object', 'properties': {
            'action': {'type': 'string', 'enum': ['play', 'next', 'prev', 'pause', 'resume', 'stop', 'mode', 'timer', 'status', 'cook_video']},
            'query': {'type': 'string'}, 'section': {'type': 'string'}, 'lesson': {'type': 'integer'},
            'video': {'type': 'boolean'}, 'tag': {'type': 'string', 'enum': ['kids', 'bedtime', 'any']},
            'mode': {'type': 'string', 'enum': ['loop', 'one', 'shuffle']}, 'minutes': {'type': 'number'}}},
    },
]
FOCUS_TOOLS = [   # 专注计时（focus.py，设计画布第 47 块）
    {
        'name': 'self.focus.control',
        'description': '专注计时（番茄钟）：「开始专注」「专注 45 分钟」action="start", minutes=分钟数（默认 25）；'
                       '「休息一下」action="break"（5 分钟）；「暂停专注」「继续」action="pause"/"resume"；「结束专注」action="stop"；'
                       '「专注的时候放雨声和鸟叫」sounds=["rain","birds"]（可选 rain 雨声、birds 鸟叫、ocean 海浪、fan 风扇、white 白噪音、pink 粉红噪音、brown 褐噪音，'
                       '最多两种，空列表表示不放）；「今天专注了多久」action="status"。调用后只说一句短的确认。',
        'inputSchema': {'type': 'object', 'properties': {
            'action': {'type': 'string', 'enum': ['start', 'break', 'pause', 'resume', 'stop', 'status']},
            'minutes': {'type': 'number'}, 'sounds': {'type': 'array', 'items': {'type': 'string'}}},
            'required': ['action']},
    },
]
PAGES = ('home', 'work', 'work.rack', 'work.desk', 'work.repo', 'work.hub', 'weather', 'focus', 'study', 'smart', 'settings',
         'settings.screen', 'settings.looks', 'settings.net', 'settings.system', 'settings.alarms', 'settings.family',
         'settings.voice', 'album', 'tools', 'tools.calc', 'tools.dict', 'tools.sched', 'tools.fx', 'tools.worldclock', 'tools.tide', 'tools.meds', 'tools.cd', 'tutor',
         'close')   # 和网关 core/agent/commands.py 的 PAGES 一致
PAGE_TOOLS = [   # 打开设备上的页面（设计画布第 53 块）
    {
        'name': 'self.screen.get_state',
        'description': '只读查询这台设备屏幕的最近上报、是否可见、对话阶段和响铃状态。unknown 表示暂无可靠上报。'
                       '跳转请求不代表已显示，必要时稍后查一次，勿循环轮询。main/home 是仪表盘首页，home 是家居。',
        'inputSchema': {'type': 'object', 'properties': {}},
    },
    {
        'name': 'self.screen.open_page',
        'description': '在设备屏幕上打开一个页面：「打开机柜」「看看机柜」page="work.rack"；「打开工作台」work；「仓库同步」work.repo；'
                       '「DeskHub」「桌面」「智能桌面」work.desk；「打开天气」weather；「专注」focus；「学习记录」study；「家居」「米家」smart；'
                       '「打开设置」settings，设置里的分类 settings.screen（屏幕和声音）/ settings.looks（外观）/ settings.net（网络）/ '
                       'settings.system（系统）/ settings.alarms（闹钟和作息）/ settings.family（家人）/ settings.voice（语音）；'
                       '「放相册」「看相册」「放家庭相册」「看看照片」album（说完进待机页轮播家庭相册）；'
                       '「工具箱」tools；「计算器」tools.calc；「英语词典」「查单词」tools.dict；「课程表」tools.sched；「汇率换算」tools.fx；'
                       '「世界时钟」「各地时间」tools.worldclock；「潮汐」「涨潮」「赶海」tools.tide；「吃药提醒」tools.meds；「倒数日」「纪念日」tools.cd；「AI 讲题」「讲题」「听写」「错题本」tutor；'
                       '「回首页」home；「关掉」「退出这个页面」close。打开后只说一句「好的」。',
        'inputSchema': {'type': 'object', 'properties': {'page': {'type': 'string', 'enum': list(PAGES)}}, 'required': ['page']},
    },
]
ALBUM_TOOLS = [   # 待机页上的家庭相册（设计画布第 66 块）
    {
        'name': 'self.album.current',
        'description': '待机页正在放的那张照片：「这张是哪年的」「这是什么时候拍的」「这张在哪个相册」。返回拍摄日期（taken）、几年前（years_ago）、相册名；'
                       '照着说，比如「这是 2023 年 11 月 15 日拍的，三年前的今天」。',
        'inputSchema': {'type': 'object', 'properties': {}},
    },
    {
        'name': 'self.album.hide',
        'description': '「别放这张了」「这张不要了」「不要放这张」：这台设备以后跳过待机页正在放的这张，马上换下一张（照片还在相册里，后台能恢复）。',
        'inputSchema': {'type': 'object', 'properties': {}},
    },
]
LISTEN_TOOLS = [   # 说完以后怎么听（设计画布第 52 块）
    {
        'name': 'self.listen.mode',
        'description': '回答完以后要不要接着听（不用再喊唤醒词）。「以后每句都要叫我」「别接着听了」mode="never"；'
                       '「以后连着聊」「回答完接着听」mode="always"；「恢复默认」「问我的时候才接着听」mode="question"。'
                       '「接着听久一点」seconds=20，「短一点」seconds=5（只有 5、10、20）。'
                       '「只听我说的」「别人说话别理」lock=true；「谁说都行」lock=false。调用后只说一句短的确认。',
        'inputSchema': {'type': 'object', 'properties': {
            'mode': {'type': 'string', 'enum': ['question', 'always', 'never']},
            'seconds': {'type': 'number'}, 'lock': {'type': 'boolean'}}},
    },
]
STUDY_TOOLS = [   # 学习陪伴（study.py，设计画布第 48 块）
    {
        'name': 'self.study.control',
        'description': '学习陪伴：孩子写作业时用设备的摄像头每分钟看一眼，驼背、离太近、玩手机、犯困时温和提醒。'
                       '「打开学习陪伴」「看着我写作业」action="on"；「关掉学习陪伴」action="off"；'
                       '「今天学得怎么样」「今天专心吗」action="status"（回答今天陪了多久、专心比例、提醒了几次）。'
                       '打开、关上时直接念工具返回的那句话。',
        'inputSchema': {'type': 'object', 'properties': {'action': {'type': 'string', 'enum': ['on', 'off', 'status']}},
                        'required': ['action']},
    },
]
PROACTIVE_TOOLS = [
    {
        'name': 'self.schedule.update',
        'description': '定时任务：到点由你（大模型）去做一件事，可以查天气、看清单、调米家，比固定文字的提醒更聪明。'
                       '「每天早上七点告诉我今天要不要带伞」action="add", time="07:00", days="daily", '
                       'prompt="查一下今天会不会下雨，下雨就提醒带伞，不下就说不用带"。只提醒一句固定的话用 self.alarm.create。'
                       'days：daily 每天、workdays 工作日、weekend 周末、once 只一次。查看 action="list"，删除 action="delete" 和 id。',
        'inputSchema': {'type': 'object', 'properties': {'action': {'type': 'string', 'enum': ['add', 'list', 'delete']},
                                                        'time': {'type': 'string'}, 'days': {'type': 'string'},
                                                        'prompt': {'type': 'string'}, 'id': {'type': 'string'}},
                        'required': ['action']},
    },
    {
        'name': 'self.translate.set',
        'description': '翻译模式：「帮我们中英互译」「我要和日本人说话，帮我翻译」时 enabled=true, a="中文", b="英文"（或日文等）。'
                       '打开后你只说译文，设备连续听 30 秒不用叫醒。「退出翻译」「不用翻译了」时 enabled=false。'
                       '调用后只说一句「好，开始中英互译」或「好，翻译结束」。',
        'inputSchema': {'type': 'object', 'properties': {'enabled': {'type': 'boolean'}, 'a': {'type': 'string'}, 'b': {'type': 'string'}},
                        'required': ['enabled']},
    },
]
COUNTDOWN_TOOLS = [   # 倒数日（工具箱的「倒数日」页，后端来自 fubin0478/thinksmart-view 的 CountdownStore）
    {
        'name': 'self.countdowns.manage',
        'description': '家里的倒数日、纪念日、生日（不是闹钟、不是倒计时）。「帮我记个倒数日：中考 2027 年 6 月 20 日」action="add", title="中考", date="2027-06-20"；'
                       '「妈妈生日是农历三月十二」action="add", title="妈妈生日", lunar_month=3, lunar_day=12, category="birthday", who="妈妈"；'
                       '「每年 10 月 1 日结婚纪念日」action="add", title="结婚纪念日", month=10, day=1, category="anniv"；'
                       '「在一起多少天了」这种已经过去的日子 kind="countup", date="起始那天"；「还有几天中考」「家里记了哪些日子」action="list", keyword=可选；'
                       '「把中考改成 6 月 21 日」action="update"；「删掉中考」action="delete", keyword="中考"；「置顶中考」action="pin"；'
                       '「打开倒数日」action="open"（屏幕上打开工具箱的倒数日页）。照返回的 text 念。',
        'inputSchema': {'type': 'object', 'properties': {
            'action': {'type': 'string', 'enum': ['add', 'update', 'list', 'delete', 'pin', 'unpin', 'open']},
            'title': {'type': 'string'}, 'keyword': {'type': 'string'},
            'date': {'type': 'string', 'description': '公历 YYYY-MM-DD（某一天、已经过了几天）；也可以写「农历三月十二」'},
            'month': {'type': 'integer'}, 'day': {'type': 'integer'},
            'lunar_month': {'type': 'integer'}, 'lunar_day': {'type': 'integer'},
            'kind': {'type': 'string', 'enum': ['once', 'yearly_solar', 'yearly_lunar', 'countup']},
            'category': {'type': 'string', 'enum': ['exam', 'birthday', 'anniv', 'life']},
            'who': {'type': 'string'}}, 'required': ['action']},
    },
]
TOOLS += QUIET_TOOLS + DOOR_TOOLS + WAKE_TOOLS + CARD_TOOLS + BROADCAST_TOOLS + PHOTO_TOOLS + LOOKS_TOOLS + KIDS_TOOLS + COOK_TOOLS + DAILY_TOOLS + FOCUS_TOOLS + STUDY_TOOLS + LISTEN_TOOLS + PAGE_TOOLS + ALBUM_TOOLS + PROACTIVE_TOOLS + COUNTDOWN_TOOLS + home_tools.TOOLS

ALARM_WHEN = ('hours', 'minutes', 'seconds', 'time', 'date', 'days_from_today')


def _alarm_args(args):
    """self.alarm.create's arguments as Client.create_alarm takes them."""
    rule = args.get('repeat')
    repeat = rule and {'type': rule, 'days': args.get('weekdays'), 'day': args.get('month_day')}
    return {'kind': args.get('kind'), 'label': args.get('label') or '', 'say': args.get('say') or '',
            'repeat': repeat, **{k: args[k] for k in ALARM_WHEN if args.get(k) is not None}}


async def _daily(client, name, args):
    if name == 'self.scene.save':
        await client.save_scene(args.get('name'), args.get('steps'))
        return {'success': True, 'note': f"以后说「{args.get('name')}」就会{args.get('steps')}"}
    if name == 'self.scene.run':
        action = args.get('action') or 'run'
        scenes = client.scenes_view()['scenes']
        if action == 'list':
            return {'scenes': scenes} if scenes else {'scenes': [], 'note': '还没有场景，可以说「以后我说『我出门了』，就……」'}
        if action == 'delete':
            await client.delete_scene(args.get('name'))
            return {'success': True}
        from .daily import find_scene
        scene = find_scene(scenes, args.get('name'))
        if not scene:
            return {'success': False, 'reason': f"没有「{args.get('name')}」这个场景", 'scenes': [x['name'] for x in scenes]}
        return {'scene': scene['name'], 'steps': scene['steps'],
                'instruction': '用你已有的工具把这些步骤一步一步做完，做完用一句话告诉用户做了什么；做不了的如实说'}
    if name == 'self.message.leave':
        action = args.get('action') or 'leave'
        if action == 'list':
            to = str(args.get('to') or '').strip()
            notes = [n for n in client.notes_view()['notes'] if not to or to in n['to'] or n['to'] in to]
            return {'notes': [{'id': n['id'], 'to': n['to'], 'from': n['from'], 'text': n['text']} for n in notes]}
        if action == 'done':
            await client.note_done(str(args.get('id') or ''))
            return {'success': True}
        note = await client.leave_note(args.get('to'), args.get('text'), args.get('sender'))
        return {'success': True, 'note': f"已经给{note['to']}留言，显示在首页的便签上"}
    if name == 'self.list.update':
        op, list_name = args.get('op'), args.get('name') or '购物清单'
        if op == 'show':
            data = await client.refresh_lists()
            items = ((data or {}).get('lists') or {}).get(list_name)
            if items is None:
                return {'success': False, 'reason': f'没有「{list_name}」这个清单', 'lists': list(((data or {}).get('lists') or {}))}
            return {'name': list_name, 'scope': '全家' if (data.get('scopes') or {}).get(list_name) == 'family' else '只在这台',
                    'todo': [x['text'] + (f"（{x['due']}{' ' + x['time'] if x.get('time') else ''}{'，' + x['repeat_text'] if x.get('repeat_text') else ''}）"
                                          if x.get('due') else '') for x in items if not x['done']],
                    'done': [x['text'] for x in items if x['done']]}
        extra = {k: args[k] for k in ('due', 'time', 'repeat') if args.get(k) not in (None, '', {})}
        if args.get('remind') or args.get('before'):
            extra['remind'] = None if args.get('remind') == 'none' else {
                'mode': args.get('remind') or 'ring', 'before': args.get('before') or [0], 'where': [client.cfg['device_id']]}
        try:
            if op == 'create_list':
                data = await client.list_change('create_list', list_name, [], scope=args.get('scope') or 'device')
            else:
                data = await client.list_change('edit' if op == 'schedule' else op, list_name, args.get('items') or [], **extra)
        except ValueError as e:
            return {'success': False, 'reason': str(e)}
        items = data['lists'].get(list_name) or []
        hit = [x for x in items if x['text'] in (args.get('items') or [])]
        return {'success': True, 'name': list_name, 'todo': [x['text'] for x in items if not x['done']],
                'scheduled': [{'text': x['text'], 'due': x.get('due'), 'time': x.get('time'), 'repeat': x.get('repeat_text'),
                               'remind': (x.get('remind') or {}).get('mode')} for x in hit if x.get('due')]}
    # self.media.play
    if (args.get('action') or 'play') == 'stop':
        await client.media_stop()
        return {'action': 'RESPONSE', 'response': '好，停了。'}
    now = await client.media_play(args.get('kind') or 'radio', args.get('name'), args.get('minutes'))
    tail = f"，{int(args['minutes'])} 分钟后停" if now['kind'] == 'sound' and args.get('minutes') else (
        '，30 分钟后停' if now['kind'] == 'sound' and args.get('minutes') is None else '')
    return {'action': 'RESPONSE', 'response': f"好，开始放{now['name']}{tail}。"}


async def _appearance(client, theme, avatar, layout=''):
    if avatar == 'photo':
        photos = client.looks_view()['photos']
        if not photos:
            return {'success': False, 'reason': '还没有用照片生成的形象：在设置页「外观」里点「用照片生成」'}
        avatar = photos[0]['id']
    try:
        view = await client.set_looks(theme=theme or None, avatar=avatar or None, layout=layout or None)
    except ValueError as e:
        return {'success': False, 'reason': str(e)}
    names = {a['id']: a['name'] for a in view['avatars'] + view['photos'] + view['pack']['recent']}
    return {'success': True, 'theme': view['themes'][view['theme']], 'avatar': names.get(view['avatar'], view['avatar']),
            'layout': view['layouts'][view['layout']]}


async def _set_home(client, place):
    if not place:
        home = client.home
        return {'home': home['name'] if home else None,
                **({} if home else {'note': '还没设住宅地址，可以说「住宅地址设成……」，或在设置页「天气播报」里按住说'})}
    try:
        found = await client.find_place(place)
    except ValueError as e:
        return {'success': False, 'reason': str(e)}
    if found.get('error'):
        return {'success': False, 'reason': found['error']}
    view = await client.set_home(found['place'])
    return {'success': True, 'home': view['home']['name']}


async def _wake_word(client, action, word):
    try:
        warning = None
        if action == 'list':
            view = client.wake_view()
        elif action == 'add':
            view, warning = await client.add_wake_word(word)
        elif action == 'remove':
            view = await client.remove_wake_word(word)
        elif action == 'reset':
            view = await client.reset_wake_words()
        else:
            return {'success': False, 'reason': 'action 只能是 list、add、remove、reset'}
    except ValueError as e:
        return {'success': False, 'reason': str(e), 'wake_words': client.wake_labels()}
    out = {'success': True, 'wake_words': [w['label'] for w in view['words']]}
    if action == 'add':
        out['added'] = next((w for w in view['words'] if w['label'] == ''.join(re.findall(r'[\u4e00-\u9fff]', word))), None)
    if warning:
        out['warning'] = warning
    if action != 'list':
        out['note'] = '已经生效；设置页「唤醒词」里能看、能删'
    return out


def _brief(view):
    return {k: view[k] for k in ('id', 'type', 'label', 'when', 'in', 'repeat') if view.get(k) not in (None, '')}


async def _wpctl(*args):
    p = await asyncio.create_subprocess_exec('wpctl', *args, stdout=asyncio.subprocess.PIPE,
                                             stderr=asyncio.subprocess.DEVNULL)
    out, _ = await p.communicate()
    return out.decode()


async def get_volume():
    m = re.search(r'([\d.]+)', await _wpctl('get-volume', '@DEFAULT_AUDIO_SINK@'))
    return round(float(m.group(1)) * 100) if m else None


async def set_volume(volume):
    await _wpctl('set-volume', '@DEFAULT_AUDIO_SINK@', f'{max(0, min(100, int(volume))) / 100:.2f}')


async def _broadcast_tool(client, args):
    """self.broadcast.update（设计画布第 82 块）。"""
    from . import broadcast
    action = args.get('action') or 'list'
    fields = {}
    if args.get('weekdays'):
        fields['days'] = args['weekdays']
    elif args.get('days'):
        fields['days'] = args['days']
    if args.get('what'):
        fields['what'] = args['what']
    if args.get('say_text'):
        fields['say'] = args['say_text']
        fields.setdefault('what', ['say'])
    try:
        if action == 'add':
            await client.set_broadcast(add={**fields, 'time': args.get('time') or '07:30', 'on': True})
        elif action in ('change', 'on', 'off', 'remove'):
            it = broadcast.find(client.broadcast, args.get('time'))
            if not it:
                raise ValueError(f"没有 {args.get('time') or '这个时间'} 的播报")
            if action == 'remove':
                await client.set_broadcast(delete=it['id'])
            else:
                if action != 'change':
                    fields['on'] = action == 'on'
                if args.get('new_time'):
                    fields['time'] = args['new_time']
                await client.set_broadcast(update=it['id'], **fields)
        elif action in ('all_on', 'all_off'):
            await client.set_broadcast(all=action == 'all_on')
    except ValueError as e:
        return {'success': False, 'reason': str(e), 'text': broadcast.describe(client.broadcast)}
    view = client.broadcast_view()
    return {'success': True, 'text': view['text'], 'home': view['home'] and view['home']['name']}


def _dumps(value):
    return json.dumps(value, ensure_ascii=False)


async def handle(payload, client=None):
    """One JSON-RPC request from the hub; returns the reply payload (None for notifications)."""
    method, req_id, params = payload.get('method'), payload.get('id'), payload.get('params') or {}
    if req_id is None:
        return None

    def result(value):
        return {'jsonrpc': '2.0', 'id': req_id, 'result': value}

    def error(message):
        return {'jsonrpc': '2.0', 'id': req_id, 'error': {'code': -32601, 'message': message}}

    if method == 'initialize':
        return result({'protocolVersion': '2024-11-05', 'capabilities': {'tools': {}},
                       'serverInfo': {'name': 'thinksmart-client', 'version': '0.1.0'}})
    if method == 'tools/list':
        return result({'tools': TOOLS})
    if method == 'tools/call':
        name, args = params.get('name'), params.get('arguments') or {}
        try:
            if name == 'self.audio_speaker.set_volume' and client:
                text = json.dumps({'success': True, 'volume': await client.set_volume(args['volume'], 'voice')})
            elif name == 'self.audio_speaker.get_volume' and client:
                text = json.dumps({'volume': await client.device_volume()})
            elif name == 'self.sleep_mode.set' and client:
                text = json.dumps({'success': True, 'sleep': await client.set_sleep(
                    enabled=args.get('enabled'), start=args.get('start'), end=args.get('end'))},
                    ensure_ascii=False)
            elif name == 'self.sleep_mode.get' and client:
                text = json.dumps({**client.sleep, 'active': client.sleeping}, ensure_ascii=False)
            elif name == 'self.screen.set_brightness' and client:
                text = json.dumps({'success': True, **await client.set_brightness(
                    level=args.get('brightness'), change=args.get('change'))})
            elif name == 'self.device.performance' and client:
                say, _ = await asyncio.get_running_loop().run_in_executor(None, client.perf.brief)
                client.events.publish('perf_open', {})
                text = _dumps({'action': 'RESPONSE', 'response': say})
            elif name == 'self.screen.get_brightness' and client:
                text = json.dumps(client.brightness())
            elif name == 'self.screen.close_photos' and client:
                closed = await client.close_photos()
                text = _dumps({'success': True, 'closed': closed} if closed else
                              {'success': True, 'closed': False, 'note': '屏幕上本来就没有在放照片'})
            elif name == 'self.alarm.create' and client:
                text = _dumps({'success': True, **_brief(await client.create_alarm(**_alarm_args(args)))})
            elif name == 'self.alarm.list' and client:
                view = client.alarm_view()
                items = [_brief(i) for i in view['items'] if not args.get('kind') or i['kind'] == args['kind']]
                text = _dumps({'items': items, 'missed_recently': len(view['missed']),
                               **({} if view['synced'] else {'note': '设备时间还没同步，闹钟暂停中'})})
            elif name == 'self.alarm.cancel' and client:
                if args.get('all'):
                    ids = [i['id'] for i in client.alarm_view()['items'] if not args.get('kind') or i['kind'] == args['kind']]
                elif args.get('id') is not None:
                    ids = [int(args['id'])]
                else:
                    raise ValueError('要传 id，或者 all=true')
                gone = [_brief(v) for v in [await client.delete_alarm(i) for i in ids] if v]
                text = _dumps({'success': True, 'cancelled': gone} if gone or args.get('all') else
                              {'success': False, 'reason': f"没有 id 为 {args['id']} 的，先用 self.alarm.list 查"})
            elif name == 'self.alarm.snooze' and client:
                minutes = int(args.get('minutes') or 10)
                found = await client.snooze_alarm(minutes)
                text = _dumps({'success': True, 'minutes': minutes, 'snoozed': [_brief(v) for v in found]} if found else
                              {'success': False, 'reason': '现在没有正在响、也没有 15 分钟内响过的闹钟',
                               'suggest': f'问用户要不要设一个 {minutes} 分钟后的闹钟（self.alarm.create）'})
            elif name == 'self.alarm.set_volume' and client:
                text = json.dumps({'success': True, 'volume': await client.set_alarm_volume(
                    volume=args.get('volume'), change=args.get('change'))})
            elif name == 'self.alarm.get_volume' and client:
                text = json.dumps({'volume': client.alarm_volume})
            elif name == 'self.wake_word.update' and client:
                text = _dumps(await _wake_word(client, args.get('action'), str(args.get('word') or '').strip()))
            elif name == 'self.quiet.set' and client:
                changes = {k: args[k] for k in ('mute', 'dnd', 'alarms') if args.get(k) is not None}
                try:
                    await client.set_quiet(by_voice=True, **changes)
                    text = _dumps({'success': True, 'text': quiet.describe(client.quiet)})
                except ValueError as e:
                    text = _dumps({'success': False, 'reason': str(e)})
            elif name == 'self.door.show' and client:
                try:
                    await client.door_show()
                    text = _dumps({'action': 'RESPONSE', 'response': '门口的画面在屏幕上。'})
                except ValueError as e:
                    text = _dumps({'success': False, 'reason': str(e)})
            elif name == 'self.broadcast.update' and client:
                text = _dumps(await _broadcast_tool(client, args))
            elif name == 'self.location.set_home' and client:
                text = _dumps(await _set_home(client, str(args.get('place') or '').strip()))
            elif name in ('self.scene.save', 'self.scene.run', 'self.message.leave', 'self.list.update', 'self.media.play') and client:
                try:
                    text = _dumps(await _daily(client, name, args))
                except ValueError as e:
                    text = _dumps({'success': False, 'reason': str(e)})
            elif name == 'self.airplay.stop_mirror' and client:
                m = client.airplay and client.airplay.mirror
                if m and m.active and m.end_session():
                    text = _dumps({'action': 'RESPONSE', 'response': '好，停了。'})
                else:
                    text = _dumps({'success': False, 'reason': '现在没有在投屏'})
            elif name == 'self.music.play' and client:
                try:
                    minutes = args.get('minutes')
                    lesson = args.get('lesson')
                    r = await client.music_control(args.get('action') or 'play', str(args.get('query') or '').strip() or None,
                                                   args.get('tag') or None, args.get('mode') or None,
                                                   minutes if isinstance(minutes, (int, float)) and minutes > 0 else None,
                                                   str(args.get('section') or '').strip() or None,
                                                   int(lesson) if isinstance(lesson, (int, float)) and lesson > 0 else None,
                                                   args.get('video') if isinstance(args.get('video'), bool) else None)
                except ValueError as e:
                    r = {'success': False, 'reason': str(e)}
                if r.get('success') and r.get('response') and set(r) <= {'success', 'response'}:
                    r = {'action': 'RESPONSE', 'response': r['response']}
                text = _dumps(r)
            elif name == 'self.focus.control' and client:
                action = args.get('action') or 'status'
                sounds = args.get('sounds')
                view = await client.focus_action(None if action == 'status' else action, args.get('minutes'),
                                                 sounds if isinstance(sounds, list) else None)
                text = _dumps({'success': True, 'phase': view['phase'], 'minutes_left': view['left'] and round(view['left'] / 60),
                               'today_minutes': view['today']['minutes'], 'today_rounds': view['today']['rounds'],
                               'sounds': view['sounds']})
            elif name == 'self.album.current' and client:
                text = _dumps(client.album_info())
            elif name == 'self.album.hide' and client:
                text = _dumps(await client.album_hide_now())
            elif name == 'self.countdowns.manage' and client:
                act = str(args.get('action') or 'list')
                body = {k: v for k, v in args.items() if v not in (None, '')}
                if act in ('pin', 'unpin'):
                    body.update(action='update', title=args.get('keyword') or args.get('title') or '', pinned=act == 'pin')
                if act == 'open':
                    client.open_page('tools.cd')
                text = _dumps(await client.countdown_tool(body))
            elif name == 'self.screen.get_state' and client:
                text = _dumps(client.screens.snapshot(client))
            elif name == 'self.screen.open_page' and client:
                page = args.get('page')
                if page in PAGES:
                    client.open_page(page)
                    text = _dumps({'success': True, 'status': 'requested', 'page': page})
                else:
                    text = _dumps({'success': False, 'reason': f'没有这个页面：{page}'})
            elif name == 'self.listen.mode' and client:
                try:
                    secs = args.get('seconds')
                    view = client.set_listen(args.get('mode'), int(secs) if isinstance(secs, (int, float)) else None,
                                             args.get('lock') if isinstance(args.get('lock'), bool) else None)
                    text = _dumps({'success': True, 'mode': view['follow_up'], 'seconds': view['seconds'], 'lock': view['lock']})
                except ValueError as e:
                    text = _dumps({'success': False, 'reason': str(e)})
            elif name == 'self.study.control' and client:
                action = args.get('action') or 'status'
                try:
                    view = await client.study_control(enabled={'on': True, 'off': False}.get(action), speak=False)
                    day = client.study.day(time.strftime('%Y-%m-%d'))
                    text = _dumps({'success': True, 'enabled': view['enabled'], 'today_minutes': day['present_minutes'],
                                   'focused_percent': day['focused_pct'], 'reminders': day['reminder_total'],
                                   'reminders_by_kind': {day['names'][k]: n for k, n in day['reminders'].items() if n},
                                   **({'action': 'RESPONSE', 'response': study.SWITCH[action]} if action in ('on', 'off') else {})})
                except ValueError as e:
                    text = _dumps({'success': False, 'reason': str(e)})
            elif name == 'self.schedule.update' and client:
                try:
                    action = args.get('action')
                    if action == 'add':
                        t = await client.task_add(args.get('time'), args.get('prompt'), args.get('days') or 'daily')
                        text = _dumps({'success': True, 'task': t})
                    elif action == 'delete':
                        await client.task_delete(str(args.get('id') or ''))
                        text = _dumps({'success': True})
                    else:
                        text = _dumps(client.tasks_view())
                except ValueError as e:
                    text = _dumps({'success': False, 'reason': str(e)})
            elif name == 'self.translate.set' and client:
                try:
                    t = await client.set_translate(args.get('enabled'), args.get('a'), args.get('b'))
                    text = _dumps({'action': 'RESPONSE', 'response': f"好，开始{t['a']}和{t['b']}互译，直接说就行。" if t['enabled'] else '好，翻译结束。'})
                except ValueError as e:
                    text = _dumps({'success': False, 'reason': str(e)})
            elif name == 'self.cooking.start' and client:
                try:
                    v = await client.cook_start(read=False)
                    text = _dumps({'action': 'RESPONSE', 'response': f"好，我们开始做{v['title']}，一共 {len(v['steps'])} 步。"
                                                                     f"第 1 步，{v['steps'][0]}"})
                except ValueError as e:
                    text = _dumps({'success': False, 'reason': str(e), 'suggest': '先用 self.screen.show_card 给出带编号步骤的菜谱'})
            elif name == 'self.kids_mode.get' and client:
                if args.get('enable') is True and not client.kids['enabled']:
                    await client.set_kids(enabled=True)
                v = client.kids_view()
                text = _dumps({'enabled': v['enabled'], 'age': v['age'], 'daily_minutes': v['daily_minutes'] or '不限',
                               'used_minutes_today': v['used_minutes'], 'bedtime': v['bedtime'] or '不限',
                               'note': '关掉儿童模式要在设置页里关' if v['enabled'] else ''})
            elif name == 'self.appearance.set' and client:
                text = _dumps(await _appearance(client, args.get('theme'), args.get('avatar'), args.get('layout')))
            elif name == 'self.photo.ask' and client:
                try:
                    started = await client.photo_start(str(args.get('question') or ''))
                    say = ('好，把东西对着屏幕上方的摄像头，我数三下就拍。' if started.get('camera')
                           else '好，用手机扫一下屏幕上的二维码，拍张照片。')
                    if not started.get('vision_ready'):
                        say += '不过网关还没配置看图模型，需要先在网关后台的大模型页里填一下。'
                    text = _dumps({'action': 'RESPONSE', 'response': say})
                except ValueError as e:
                    text = _dumps({'success': False, 'reason': str(e)})
            elif name == 'self.photo.cancel' and client:
                await client.photo_cancel()
                text = _dumps({'action': 'RESPONSE', 'response': '好，不拍了。'})
            elif name == 'self.screen.show_card' and client:
                client.show_card(args.get('title'), args.get('markdown'), args.get('images'))
                text = _dumps({'success': True, 'note': '已经显示在屏幕的对话里了，回答只用一句话，不要念内容'})
            elif name in home_tools.NAMES and client:
                try:
                    text = await home_tools.handle(name, args, client.mijia)
                except asyncio.TimeoutError:
                    text = _dumps({'success': False, 'reason': '米家云没有及时响应，稍后再试'})
            else:
                return error(f'Unknown tool: {name}')
        except Exception as e:
            log.exception('tool %s failed', name)
            return result({'content': [{'type': 'text', 'text': str(e)}], 'isError': True})
        return result({'content': [{'type': 'text', 'text': text}], 'isError': False})
    return error(f'Method not implemented: {method}')
