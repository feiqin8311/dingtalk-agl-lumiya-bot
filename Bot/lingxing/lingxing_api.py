# !/usr/bin/env python
# -*- coding: utf-8 -*-
"""Lingxing OpenAPI helpers (fetch shipment remark/备货字段)."""

from __future__ import annotations

import base64
import copy
import hashlib
import os
import time
from typing import Optional, Union

import aiohttp
import orjson
from Crypto.Cipher import AES

from .. import config
from ..core.remark import render_lingxing_remark
from ..core.state import get_last_shipment

BLOCK_SIZE = 16  # Bytes
DEFAULT_ROUTE = "/erp/sc/routing/storage/shipment/getInboundShipmentListMwsDetail"
UPDATE_ROUTE = "/erp/sc/routing/storage/shipment/updateInboundShipmentListMws"
LOCAL_PRODUCT_ROUTE = "/erp/sc/routing/data/local_inventory/batchGetProductInfo"


def _do_pad(text: str) -> str:
    return text + (BLOCK_SIZE - len(text) % BLOCK_SIZE) * chr(BLOCK_SIZE - len(text) % BLOCK_SIZE)


def _aes_encrypt(key: str, data: str) -> str:
    key_bytes = key.encode("utf-8")
    data = _do_pad(data)
    cipher = AES.new(key_bytes, AES.MODE_ECB)
    result = cipher.encrypt(data.encode())
    encode_str = base64.b64encode(result)
    return encode_str.decode("utf-8")


def _md5_encrypt(text: str) -> str:
    md = hashlib.md5()
    md.update(text.encode("utf-8"))
    return md.hexdigest()


class HttpBase:
    def __init__(self, default_timeout: int = 30):
        self.default_timeout = default_timeout

    async def request(
        self,
        method: str,
        req_url: str,
        params: Optional[dict] = None,
        json: Optional[dict] = None,
        headers: Optional[dict] = None,
        **kwargs,
    ) -> dict:
        timeout = kwargs.pop("timeout", self.default_timeout)
        ssl = kwargs.pop("ssl", None)
        data = orjson.dumps(json, option=orjson.OPT_SORT_KEYS) if json else None

        proxy_url = os.getenv("LINGXING_PROXY")
        if proxy_url and proxy_url.startswith("socks5://") and not proxy_url.startswith("socks5h://"):
            proxy_url = "socks5h" + proxy_url[len("socks5"):]
        connector = None
        if proxy_url:
            try:
                from aiohttp_socks import ProxyConnector

                connector = ProxyConnector.from_url(proxy_url, verify_ssl=ssl is not False)
            except ImportError as exc:
                raise RuntimeError("需要安装 aiohttp_socks 才能使用 SOCKS 代理: pip install aiohttp_socks") from exc

        async with aiohttp.ClientSession(connector=connector, trust_env=True) as aio_session:
            async with aio_session.request(
                method=method,
                url=req_url,
                params=params,
                data=data,
                timeout=timeout,
                headers=headers,
                ssl=ssl,
                proxy=None if proxy_url else None,
                **kwargs,
            ) as resp:
                if resp.status != 200:
                    raise ValueError(f"Response error, status code: {resp.status}, body: {await resp.text()}")
                return await resp.json()


class SignBase:
    @classmethod
    def generate_sign(cls, encrypt_key: str, request_params: dict) -> str:
        canonical_querystring = cls.format_params(request_params)
        md5_str = _md5_encrypt(canonical_querystring).upper()
        return _aes_encrypt(encrypt_key, md5_str)

    @classmethod
    def format_params(cls, request_params: Union[None, dict] = None) -> str:
        if not request_params or not isinstance(request_params, dict):
            return ""
        canonical_strs = []
        sort_keys = sorted(request_params.keys())
        for key in sort_keys:
            value = request_params[key]
            if value == "":
                continue
            if isinstance(value, (dict, list)):
                canonical_strs.append(f"{key}={orjson.dumps(value, option=orjson.OPT_SORT_KEYS).decode()}")
            else:
                canonical_strs.append(f"{key}={value}")
        return "&".join(canonical_strs)


class OpenApiBase:
    def __init__(self, host: str, app_id: str, app_secret: str, request_kwargs: Optional[dict] = None):
        self.host = host
        self.app_id = app_id
        self.app_secret = app_secret
        self.request_kwargs = request_kwargs or {}

    async def request(
        self,
        access_token: str,
        route_name: str,
        method: str,
        req_params: Optional[dict] = None,
        req_body: Optional[dict] = None,
        **kwargs,
    ) -> dict:
        req_url = self.host + route_name
        headers = kwargs.pop("headers", {})

        req_params = req_params or {}
        gen_sign_params = copy.deepcopy(req_body) if req_body else {}
        if req_params:
            gen_sign_params.update(req_params)

        sign_params = {
            "app_key": self.app_id,
            "access_token": access_token,
            "timestamp": f"{int(time.time())}",
        }
        gen_sign_params.update(sign_params)
        sign = SignBase.generate_sign(self.app_id, gen_sign_params)
        sign_params["sign"] = sign
        req_params.update(sign_params)

        if req_body and "Content-Type" not in headers:
            headers["Content-Type"] = "application/json"
        merged_kwargs = {**self.request_kwargs, **kwargs}
        return await HttpBase().request(
            method,
            req_url,
            params=req_params,
            headers=headers,
            json=req_body,
            **merged_kwargs,
        )


async def _fetch_access_token(ssl_verify: bool) -> str:
    token_url = config.LINGXING_TOKEN_URL
    token_request_key = config.LINGXING_TOKEN_REQUEST_KEY or config.LINGXING_API_KEY
    if not token_url or not token_request_key:
        raise ValueError("未配置领星 API token 地址或 token request key。")

    ssl = None if ssl_verify else False
    async with aiohttp.ClientSession(trust_env=True) as session:
        async with session.post(token_url, json={"api_key": token_request_key}, ssl=ssl) as resp:
            token_resp = await resp.json()
    access_token = token_resp.get("access_token")
    if not access_token:
        raise RuntimeError(f"获取领星 access_token 失败: {token_resp}")
    return access_token


async def fetch_shipment_detail(shipment_sn: str) -> dict:
    if not shipment_sn:
        raise ValueError("缺少发货单号(shipment_sn)。")
    if not config.LINGXING_API_HOST or not config.LINGXING_API_KEY:
        raise ValueError("未配置 LINGXING_API_HOST / LINGXING_API_KEY。")

    ssl_verify = config.LINGXING_SSL_VERIFY
    request_kwargs = {} if ssl_verify else {"ssl": False}
    op_api = OpenApiBase(
        config.LINGXING_API_HOST,
        config.LINGXING_API_KEY,
        config.LINGXING_API_SECRET,
        request_kwargs=request_kwargs,
    )
    access_token = await _fetch_access_token(ssl_verify)
    req_body = {"shipment_sn": shipment_sn}
    return await op_api.request(access_token, DEFAULT_ROUTE, "POST", req_body=req_body)


async def get_shipment_remark(shipment_sn: str) -> Optional[str]:
    detail = await fetch_shipment_detail(shipment_sn)
    data = detail.get("data")
    if isinstance(data, dict):
        return data.get("remark")
    if isinstance(data, list) and data:
        if isinstance(data[0], dict):
            return data[0].get("remark")
    return None


async def batch_get_local_product_info(skus: list[str]) -> dict:
    if not skus:
        raise ValueError("缺少 SKU 列表。")
    if not config.LINGXING_API_HOST or not config.LINGXING_API_KEY:
        raise ValueError("未配置 LINGXING_API_HOST / LINGXING_API_KEY。")

    ssl_verify = config.LINGXING_SSL_VERIFY
    request_kwargs = {} if ssl_verify else {"ssl": False}
    op_api = OpenApiBase(
        config.LINGXING_API_HOST,
        config.LINGXING_API_KEY,
        config.LINGXING_API_SECRET,
        request_kwargs=request_kwargs,
    )
    access_token = await _fetch_access_token(ssl_verify)
    req_body = {"skus": skus}
    return await op_api.request(access_token, LOCAL_PRODUCT_ROUTE, "POST", req_body=req_body)


def _compose_updated_remark(current: Optional[str], append_text: str) -> str:
    current = (current or "").strip()
    if current:
        return f"{current}\n{append_text}"
    return append_text


def _get_summary_for_shipment(shipment_sn: str, user_id: str) -> tuple[Optional[dict], Optional[str]]:
    last = get_last_shipment(user_id) or {}
    last_sn = last.get("order_no")
    if last_sn and last_sn != shipment_sn:
        return None, None
    return last.get("packing_summary"), last.get("pickup_arrival_date")


def _resolve_shipment_sn(shipment_sn: Optional[str], user_id: str) -> str:
    last = get_last_shipment(user_id) or {}
    last_sn = last.get("order_no")
    if last_sn:
        return last_sn
    if shipment_sn:
        return shipment_sn
    raise ValueError("未找到发货单号，请先发送发货单号或在命令中提供。")


async def update_shipment_remark(shipment_sn: str, remark: str) -> dict:
    if not shipment_sn:
        raise ValueError("缺少发货单号(shipment_sn)。")
    if not remark:
        raise ValueError("缺少备注内容(remark)。")
    if not config.LINGXING_API_HOST or not config.LINGXING_API_KEY:
        raise ValueError("未配置 LINGXING_API_HOST / LINGXING_API_KEY。")

    ssl_verify = config.LINGXING_SSL_VERIFY
    request_kwargs = {} if ssl_verify else {"ssl": False}
    op_api = OpenApiBase(
        config.LINGXING_API_HOST,
        config.LINGXING_API_KEY,
        config.LINGXING_API_SECRET,
        request_kwargs=request_kwargs,
    )
    access_token = await _fetch_access_token(ssl_verify)
    req_body = {"shipment_sn": shipment_sn, "remark": remark}
    return await op_api.request(access_token, UPDATE_ROUTE, "POST", req_body=req_body)


async def get_and_update_shipment_remark(user_id: str, shipment_sn: Optional[str] = None) -> dict:
    shipment_sn = _resolve_shipment_sn(shipment_sn, user_id)
    current = await get_shipment_remark(shipment_sn)
    summary, pickup_date = _get_summary_for_shipment(shipment_sn, user_id)
    append_text = render_lingxing_remark(config.LINGXING_REMARK, summary, date_str=pickup_date)
    target = _compose_updated_remark(current, append_text)
    response = await update_shipment_remark(shipment_sn, target)
    return {"shipment_sn": shipment_sn, "current": current, "updated": target, "response": response}


def get_shipment_remark_sync(shipment_sn: str) -> Optional[str]:
    import asyncio

    return asyncio.run(get_shipment_remark(shipment_sn))
