# -*- coding: utf-8 -*-
"""按行内容压缩海报墙布局。

窗口里的行是绝对定位的，隐藏一行会留下同样高度的空隙。
这里在开窗前按“哪些行没有内容”重新生成一份 XML：
  - 删掉空行的 group
  - 把后面的行整体上移
  - 同步更新 group 700 的滑动偏移，保持聚焦行落在同一基线
"""

import os
import re
import xml.etree.ElementTree as ET

ROWS = ('808', '801', '810', '802', '803', '806', '805', '807', '804')
BASELINE = 540


def _top(element):
    node = element.find('top')
    if node is not None and (node.text or '').strip().lstrip('-').isdigit():
        return int(node.text)
    return None


def _set_top(element, value):
    node = element.find('top')
    if node is not None:
        node.text = str(value)


def _row_start(group):
    """行的起始 y：group 自带 top 用 group，否则取直接子 label/list 的最小 top。"""
    own = _top(group)
    if own is not None:
        return own
    tops = [_top(child) for child in group.findall('control')
            if child.get('type') in ('label', 'list')]
    tops = [t for t in tops if t is not None]
    return min(tops) if tops else 0


def compact(addon_path, xml_name, hidden, out_name='Custom_5111_Auto.xml'):
    """生成压缩后的窗口 XML，返回文件名；失败时抛异常由调用方回退。"""
    base = os.path.join(addon_path, 'resources', 'skins', 'Default', '1080i')
    tree = ET.parse(os.path.join(base, xml_name))
    root = tree.getroot()
    body = root.find('controls/control[@id="700"]')
    if body is None:
        raise ValueError('group 700 not found')

    groups = {}
    order = []
    for child in body.findall('control'):
        gid = child.get('id')
        if gid in ROWS:
            groups[gid] = child
            order.append(gid)

    starts = {gid: _row_start(groups[gid]) for gid in order}
    spans = {}
    for index, gid in enumerate(order):
        nxt = order[index + 1] if index + 1 < len(order) else None
        spans[gid] = (starts[nxt] - starts[gid]) if nxt else 600

    shift = 0
    for gid in order:
        group = groups[gid]
        own = _top(group)
        if own is not None:
            _set_top(group, own - shift)
        for child in group.findall('control'):
            if child.get('type') in ('label', 'list'):
                value = _top(child)
                if value is not None:
                    _set_top(child, value - shift)
        if gid in hidden:
            body.remove(group)
            shift += spans[gid]

    list_rows = {}
    list_tops = {}
    row_starts = {}
    for gid in order:
        for child in groups[gid].findall('control'):
            if child.get('type') == 'list':
                list_rows[child.get('id')] = gid
        if gid in hidden:
            continue
        row_starts[gid] = _row_start(groups[gid])
        for child in groups[gid].findall('control'):
            if child.get('type') == 'list':
                list_tops[child.get('id')] = _top(child)

    for anim in list(body.findall('animation')):
        found = re.search(r'Control\.HasFocus\((\d+)\)', anim.get('condition') or '')
        if not found:
            continue
        control_id = found.group(1)
        if list_rows.get(control_id) in hidden:
            body.remove(anim)
            continue
        top = list_tops.get(control_id)
        if top is None and control_id == '1003':
            # 类型卡片面板：以所在 group 的 top 作为行锚点
            top = row_starts.get('802')
        if top is None:
            continue
        effect = anim.find('effect')
        if effect is not None and effect.get('type') == 'slide':
            # 只向上滑动；行本来就在基线以上时保持原位
            offset = min(0, BASELINE - top)
            effect.set('end', '0,%d' % offset)

    # 可见行上下导航重排：跳过被隐藏的行，最后一行向下循环回第一行
    visible = [gid for gid in order if gid not in hidden]

    def nav_id(gid):
        group = groups[gid]
        for child in group.findall('control'):
            if child.get('type') in ('list', 'panel') and child.get('id'):
                return child.get('id')
        return None

    def set_nav(control, tag, value):
        node = control.find(tag)
        if node is None:
            node = ET.SubElement(control, tag)
        node.text = str(value)

    for index, gid in enumerate(visible):
        control_id = nav_id(gid)
        if not control_id:
            continue
        control = None
        for child in groups[gid].findall('control'):
            if child.get('id') == control_id:
                control = child
                break
        if control is None:
            continue
        down_id = nav_id(visible[index + 1]) if index + 1 < len(visible) else nav_id(visible[0])
        up_id = nav_id(visible[index - 1]) if index > 0 else '1001'
        if down_id:
            set_nav(control, 'ondown', down_id)
        if up_id:
            set_nav(control, 'onup', up_id)

    out_path = os.path.join(base, out_name)
    tree.write(out_path, encoding='utf-8', xml_declaration=True)
    return out_name
