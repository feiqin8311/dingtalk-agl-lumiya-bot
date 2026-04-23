# !/usr/bin/env python
# -*- coding: utf-8 -*-
"""Address parsing helpers."""

from __future__ import annotations

import re
from typing import Dict


_MUNICIPALITIES = {"北京", "天津", "上海", "重庆"}


def parse_cn_address(addr: str) -> Dict[str, str]:
    text = (addr or "").strip()
    province = city = district = street = ""

    for muni in _MUNICIPALITIES:
        if text.startswith(muni):
            province = muni + "市"
            if text.startswith(province):
                text = text[len(province):]
            else:
                text = text[len(muni):]
            city = province
            break
    else:
        match = re.match(r"^(?P<province>.+?(省|自治区|特别行政区))", text)
        if match:
            province = match.group("province")
            text = text[match.end():]
        match = re.match(r"^(?P<city>.+?(市|州|盟|地区))", text)
        if match:
            city = match.group("city")
            text = text[match.end():]

    match = re.match(r"^(?P<district>.+?(区|县|市|旗))", text)
    if match:
        district = match.group("district")
        text = text[match.end():]

    match = re.match(r"^(?P<street>.+?(街道|镇|乡|办事处|开发区|工业区|新区|园区))", text)
    if match:
        street = match.group("street")

    return {
        "province": province,
        "city": city,
        "district": district,
        "street": street,
    }
