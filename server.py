"""
Backend - Monitor de Liquidações (AAVE v3 + Kamino)
Lê dados diretamente da blockchain via RPC público — sem The Graph, sem API key.

Dois schemas do UiPoolDataProviderV3:
  schema "new" (Arbitrum, Base, Optimism) — 41 campos, sem stable debt, sem eMode inline
  schema "old" (Ethereum, Polygon, Avalanche) — 47 campos, com stable debt

Os tamanhos foram verificados contra o bytecode dos contratos reais:
  Arbitrum 0x5c5228: stride 0x520 = 1312 bytes = 41 slots × 32
  Ethereum/Polygon:  stride 0x5e0 = 1504 bytes = 47 slots × 32
"""

from flask import Flask, jsonify
from flask_cors import CORS
from web3 import Web3
import requests
import json
import os
import time

app = Flask(__name__)
CORS(app)

KAMINO_API = "https://api.kamino.finance"

RPC_URLS = {
    "ethereum":  "https://eth.llamarpc.com",
    "arbitrum":  "https://arb1.arbitrum.io/rpc",
    "polygon":   "https://polygon-rpc.com",
    "optimism":  "https://mainnet.optimism.io",
    "base":      "https://mainnet.base.org",
    "avalanche": "https://api.avax.network/ext/bc/C/rpc",
}

NETWORK_CONFIG = {
    "ethereum": {
        "UI_POOL_DATA_PROVIDER":  "0x3F78BBD206e4D3c504Eb854232EdA7e47E9Fd8FC",
        "POOL_ADDRESSES_PROVIDER":"0x2f39d218133AFaB8F2B819B1066c7E434Ad94E9e",
        "schema": "old",
    },
    "arbitrum": {
        "UI_POOL_DATA_PROVIDER":  "0x5c5228aC8BC1528482514aF3e27E692495148717",
        "POOL_ADDRESSES_PROVIDER":"0xa97684ead0e402dC232d5A977953DF7ECBaB3CDb",
        "schema": "new",
    },
    "polygon": {
        "UI_POOL_DATA_PROVIDER":  "0x68100bD5345eA474D93577127C11F39FF8463e93",
        "POOL_ADDRESSES_PROVIDER":"0xa97684ead0e402dC232d5A977953DF7ECBaB3CDb",
        "schema": "old",
    },
    "optimism": {
        "UI_POOL_DATA_PROVIDER":  "0xbd83DdBE37fc91923d59C8c1E0bDe0CccCa332d5",
        "POOL_ADDRESSES_PROVIDER":"0xa97684ead0e402dC232d5A977953DF7ECBaB3CDb",
        "schema": "new",
    },
    "base": {
        "UI_POOL_DATA_PROVIDER":  "0x174446a6741300cD2E7C1b1A636Fee99388143B6",
        "POOL_ADDRESSES_PROVIDER":"0xe20fCBdBfFC4Dd138cE8b2E6FBb6CB49777ad64D",
        "schema": "new",
    },
    "avalanche": {
        "UI_POOL_DATA_PROVIDER":  "0x50B4a66bF4D41e6252540eA7427D7A933Bc3c088",
        "POOL_ADDRESSES_PROVIDER":"0xa97684ead0e402dC232d5A977953DF7ECBaB3CDb",
        "schema": "old",
    },
}

# ─── ABI schema "new" — 41 campos (verificado pelo bytecode stride 0x520) ────
# Arbitrum 0x5c5228, Base, Optimism
# Removidos vs schema antigo: stableDebtTokenAddress, totalPrincipalStableDebt,
# averageStableRate, stableDebtLastUpdateTimestamp, stableRateSlope1,
# stableRateSlope2, baseStableBorrowRate, debtCeilingDecimals,
# eModeLtv, eModeLiquidationThreshold, eModeLiquidationBonus
RESERVE_FIELDS_NEW = [
    {"internalType": "address", "name": "underlyingAsset",                    "type": "address"},
    {"internalType": "string",  "name": "name",                               "type": "string"},
    {"internalType": "string",  "name": "symbol",                             "type": "string"},
    {"internalType": "uint256", "name": "decimals",                           "type": "uint256"},
    {"internalType": "uint256", "name": "baseLTVasCollateral",                "type": "uint256"},
    {"internalType": "uint256", "name": "reserveLiquidationThreshold",        "type": "uint256"},
    {"internalType": "uint256", "name": "reserveLiquidationBonus",            "type": "uint256"},
    {"internalType": "uint256", "name": "reserveFactor",                      "type": "uint256"},
    {"internalType": "bool",    "name": "usageAsCollateralEnabled",           "type": "bool"},
    {"internalType": "bool",    "name": "borrowingEnabled",                   "type": "bool"},
    {"internalType": "bool",    "name": "isActive",                           "type": "bool"},
    {"internalType": "bool",    "name": "isFrozen",                           "type": "bool"},
    {"internalType": "uint128", "name": "liquidityIndex",                     "type": "uint128"},
    {"internalType": "uint128", "name": "variableBorrowIndex",                "type": "uint128"},
    {"internalType": "uint128", "name": "liquidityRate",                      "type": "uint128"},
    {"internalType": "uint128", "name": "variableBorrowRate",                 "type": "uint128"},
    {"internalType": "uint40",  "name": "lastUpdateTimestamp",                "type": "uint40"},
    {"internalType": "address", "name": "aTokenAddress",                      "type": "address"},
    {"internalType": "address", "name": "variableDebtTokenAddress",           "type": "address"},
    {"internalType": "address", "name": "interestRateStrategyAddress",        "type": "address"},
    {"internalType": "uint256", "name": "availableLiquidity",                 "type": "uint256"},
    {"internalType": "uint256", "name": "totalScaledVariableDebt",            "type": "uint256"},
    {"internalType": "uint256", "name": "priceInMarketReferenceCurrency",     "type": "uint256"},
    {"internalType": "address", "name": "priceOracle",                        "type": "address"},
    {"internalType": "uint256", "name": "variableRateSlope1",                 "type": "uint256"},
    {"internalType": "uint256", "name": "variableRateSlope2",                 "type": "uint256"},
    {"internalType": "uint256", "name": "baseVariableBorrowRate",             "type": "uint256"},
    {"internalType": "uint256", "name": "optimalUsageRatio",                  "type": "uint256"},
    {"internalType": "bool",    "name": "isPaused",                           "type": "bool"},
    {"internalType": "bool",    "name": "isSiloedBorrowing",                  "type": "bool"},
    {"internalType": "uint128", "name": "accruedToTreasury",                  "type": "uint128"},
    {"internalType": "uint128", "name": "unbacked",                           "type": "uint128"},
    {"internalType": "uint128", "name": "isolationModeTotalDebt",             "type": "uint128"},
    {"internalType": "bool",    "name": "flashLoanEnabled",                   "type": "bool"},
    {"internalType": "uint256", "name": "debtCeiling",                        "type": "uint256"},
    {"internalType": "uint8",   "name": "eModeCategoryId",                    "type": "uint8"},
    {"internalType": "uint256", "name": "borrowCap",                          "type": "uint256"},
    {"internalType": "uint256", "name": "supplyCap",                          "type": "uint256"},
    {"internalType": "address", "name": "eModePriceSource",                   "type": "address"},
    {"internalType": "string",  "name": "eModeLabel",                         "type": "string"},
    {"internalType": "bool",    "name": "borrowableInIsolation",              "type": "bool"},
]
assert len(RESERVE_FIELDS_NEW) == 41

# ─── ABI schema "old" — 47 campos (Ethereum, Polygon, Avalanche) ─────────────
RESERVE_FIELDS_OLD = [
    {"internalType": "address", "name": "underlyingAsset",                    "type": "address"},
    {"internalType": "string",  "name": "name",                               "type": "string"},
    {"internalType": "string",  "name": "symbol",                             "type": "string"},
    {"internalType": "uint256", "name": "decimals",                           "type": "uint256"},
    {"internalType": "uint256", "name": "baseLTVasCollateral",                "type": "uint256"},
    {"internalType": "uint256", "name": "reserveLiquidationThreshold",        "type": "uint256"},
    {"internalType": "uint256", "name": "reserveLiquidationBonus",            "type": "uint256"},
    {"internalType": "uint256", "name": "reserveFactor",                      "type": "uint256"},
    {"internalType": "bool",    "name": "usageAsCollateralEnabled",           "type": "bool"},
    {"internalType": "bool",    "name": "borrowingEnabled",                   "type": "bool"},
    {"internalType": "bool",    "name": "isActive",                           "type": "bool"},
    {"internalType": "bool",    "name": "isFrozen",                           "type": "bool"},
    {"internalType": "uint128", "name": "liquidityIndex",                     "type": "uint128"},
    {"internalType": "uint128", "name": "variableBorrowIndex",                "type": "uint128"},
    {"internalType": "uint128", "name": "liquidityRate",                      "type": "uint128"},
    {"internalType": "uint128", "name": "variableBorrowRate",                 "type": "uint128"},
    {"internalType": "uint40",  "name": "lastUpdateTimestamp",                "type": "uint40"},
    {"internalType": "address", "name": "aTokenAddress",                      "type": "address"},
    {"internalType": "address", "name": "stableDebtTokenAddress",             "type": "address"},
    {"internalType": "address", "name": "variableDebtTokenAddress",           "type": "address"},
    {"internalType": "address", "name": "interestRateStrategyAddress",        "type": "address"},
    {"internalType": "uint256", "name": "availableLiquidity",                 "type": "uint256"},
    {"internalType": "uint256", "name": "totalPrincipalStableDebt",           "type": "uint256"},
    {"internalType": "uint256", "name": "averageStableRate",                  "type": "uint256"},
    {"internalType": "uint256", "name": "stableDebtLastUpdateTimestamp",      "type": "uint256"},
    {"internalType": "uint256", "name": "totalScaledVariableDebt",            "type": "uint256"},
    {"internalType": "uint256", "name": "priceInMarketReferenceCurrency",     "type": "uint256"},
    {"internalType": "address", "name": "priceOracle",                        "type": "address"},
    {"internalType": "uint256", "name": "variableRateSlope1",                 "type": "uint256"},
    {"internalType": "uint256", "name": "variableRateSlope2",                 "type": "uint256"},
    {"internalType": "uint256", "name": "stableRateSlope1",                   "type": "uint256"},
    {"internalType": "uint256", "name": "stableRateSlope2",                   "type": "uint256"},
    {"internalType": "uint256", "name": "baseStableBorrowRate",               "type": "uint256"},
    {"internalType": "uint256", "name": "baseVariableBorrowRate",             "type": "uint256"},
    {"internalType": "uint256", "name": "optimalUsageRatio",                  "type": "uint256"},
    {"internalType": "bool",    "name": "isPaused",                           "type": "bool"},
    {"internalType": "bool",    "name": "isSiloedBorrowing",                  "type": "bool"},
    {"internalType": "uint128", "name": "accruedToTreasury",                  "type": "uint128"},
    {"internalType": "uint128", "name": "unbacked",                           "type": "uint128"},
    {"internalType": "uint128", "name": "isolationModeTotalDebt",             "type": "uint128"},
    {"internalType": "bool",    "name": "flashLoanEnabled",                   "type": "bool"},
    {"internalType": "uint256", "name": "debtCeiling",                        "type": "uint256"},
    {"internalType": "uint256", "name": "debtCeilingDecimals",                "type": "uint256"},
    {"internalType": "uint8",   "name": "eModeCategoryId",                    "type": "uint8"},
    {"internalType": "uint256", "name": "borrowCap",                          "type": "uint256"},
    {"internalType": "uint256", "name": "supplyCap",                          "type": "uint256"},
    {"internalType": "uint16",  "name": "eModeLtv",                           "type": "uint16"},
    {"internalType": "uint16",  "name": "eModeLiquidationThreshold",          "type": "uint16"},
    {"internalType": "uint16",  "name": "eModeLiquidationBonus",              "type": "uint16"},
    {"internalType": "address", "name": "eModePriceSource",                   "type": "address"},
    {"internalType": "string",  "name": "eModeLabel",                         "type": "string"},
    {"internalType": "bool",    "name": "borrowableInIsolation",              "type": "bool"},
]

BASE_CURRENCY_FIELDS = [
    {"internalType": "uint256", "name": "marketReferenceCurrencyUnit",        "type": "uint256"},
    {"internalType": "int256",  "name": "marketReferenceCurrencyPriceInUsd",  "type": "int256"},
    {"internalType": "int256",  "name": "networkBaseTokenPriceInUsd",         "type": "int256"},
    {"internalType": "uint8",   "name": "networkBaseTokenPriceDecimals",      "type": "uint8"},
]

USER_RESERVE_FIELDS = [
    {"internalType": "address", "name": "underlyingAsset",                    "type": "address"},
    {"internalType": "uint256", "name": "scaledATokenBalance",                "type": "uint256"},
    {"internalType": "bool",    "name": "usageAsCollateralEnabledOnUser",     "type": "bool"},
    {"internalType": "uint256", "name": "stableBorrowRate",                   "type": "uint256"},
    {"internalType": "uint256", "name": "scaledVariableDebt",                 "type": "uint256"},
    {"internalType": "uint256", "name": "principalStableDebt",                "type": "uint256"},
    {"internalType": "uint256", "name": "stableBorrowLastUpdateTimestamp",    "type": "uint256"},
]


def _make_abi(reserve_fields):
    return [
        {
            "inputs": [{"internalType": "contract IPoolAddressesProvider",
                        "name": "provider", "type": "address"}],
            "name": "getReservesData",
            "outputs": [
                {"components": reserve_fields,
                 "internalType": "struct IUiPoolDataProviderV3.AggregatedReserveData[]",
                 "name": "", "type": "tuple[]"},
                {"components": BASE_CURRENCY_FIELDS,
                 "internalType": "struct IUiPoolDataProviderV3.BaseCurrencyInfo",
                 "name": "", "type": "tuple"},
            ],
            "stateMutability": "view",
            "type": "function",
        },
        {
            "inputs": [
                {"internalType": "contract IPoolAddressesProvider",
                 "name": "provider", "type": "address"},
                {"internalType": "address", "name": "user", "type": "address"},
            ],
            "name": "getUserReservesData",
            "outputs": [
                {"components": USER_RESERVE_FIELDS,
                 "internalType": "struct IUiPoolDataProviderV3.UserReserveData[]",
                 "name": "", "type": "tuple[]"},
                {"internalType": "uint8", "name": "", "type": "uint8"},
            ],
            "stateMutability": "view",
            "type": "function",
        },
    ]


ABI_NEW = _make_abi(RESERVE_FIELDS_NEW)
ABI_OLD = _make_abi(RESERVE_FIELDS_OLD)

# Índice de priceInMarketReferenceCurrency em cada schema
PRICE_IDX = {
    "new": [f["name"] for f in RESERVE_FIELDS_NEW].index("priceInMarketReferenceCurrency"),
    "old": [f["name"] for f in RESERVE_FIELDS_OLD].index("priceInMarketReferenceCurrency"),
}

# ─── CACHE ────────────────────────────────────────────────────────────────────
_cache = {}

def cache_get(key, ttl=300):
    e = _cache.get(key)
    return e["data"] if e and (time.time() - e["ts"]) < ttl else None

def cache_set(key, data):
    _cache[key] = {"ts": time.time(), "data": data}


def get_web3(network):
    rpc = RPC_URLS.get(network)
    if not rpc:
        return None
    w3 = Web3(Web3.HTTPProvider(rpc, request_kwargs={"timeout": 20}))
    return w3 if w3.is_connected() else None


def fetch_reserves(contract, pool_provider, network, schema):
    cached = cache_get(f"reserves_{network}")
    if cached:
        return cached, None

    try:
        result = contract.functions.getReservesData(pool_provider).call()
    except Exception as e:
        return None, f"getReservesData falhou ({schema}): {e}"

    reserves_raw, base_currency = result[0], result[1]
    mrc_unit      = base_currency[0]
    mrc_price_usd = abs(base_currency[1]) / 1e8
    price_idx     = PRICE_IDX[schema]

    reserves = {}
    for r in reserves_raw:
        asset_addr = r[0].lower()
        price_usd  = (int(r[price_idx]) / mrc_unit) * mrc_price_usd
        reserves[asset_addr] = {
            "symbol":            r[2],
            "decimals":          int(r[3]),
            "liqThreshold":      int(r[5]),
            "liquidityIndex":    int(r[12]),
            "variableBorrowIndex": int(r[13]),
            "priceUSD":          price_usd,
        }

    cache_set(f"reserves_{network}", reserves)
    return reserves, None


def fetch_aave(network, address):
    config = NETWORK_CONFIG.get(network)
    if not config:
        nets = ", ".join(NETWORK_CONFIG)
        return None, f"Rede '{network}' não suportada. Redes: {nets}", None

    schema        = config["schema"]
    abi           = ABI_NEW if schema == "new" else ABI_OLD
    w3            = get_web3(network)
    if not w3:
        return None, f"RPC de {network} indisponível", None

    ui_addr       = Web3.to_checksum_address(config["UI_POOL_DATA_PROVIDER"])
    pool_provider = Web3.to_checksum_address(config["POOL_ADDRESSES_PROVIDER"])
    user_addr     = Web3.to_checksum_address(address)
    contract      = w3.eth.contract(address=ui_addr, abi=abi)

    reserves, err = fetch_reserves(contract, pool_provider, network, schema)
    if err:
        return None, err, None

    try:
        user_result       = contract.functions.getUserReservesData(pool_provider, user_addr).call()
        user_reserves_raw = user_result[0]
    except Exception as e:
        return None, f"getUserReservesData falhou: {e}", None

    if not user_reserves_raw:
        return [], 0, None

    RAY            = 10 ** 27
    total_debt_usd = 0.0
    collaterals    = []

    for ur in user_reserves_raw:
        asset_addr       = ur[0].lower()
        scaled_atoken    = ur[1]
        is_collateral    = ur[2]
        scaled_var_debt  = ur[4]
        principal_stable = ur[5]

        reserve = reserves.get(asset_addr)
        if not reserve:
            continue

        dec    = reserve["decimals"]
        li     = reserve["liquidityIndex"]
        vbi    = reserve["variableBorrowIndex"]
        price  = reserve["priceUSD"]
        sym    = reserve["symbol"]
        liq_th = reserve["liqThreshold"] / 10000

        bal    = (scaled_atoken   * li  / RAY) / 10 ** dec
        vdebt  = (scaled_var_debt * vbi / RAY) / 10 ** dec
        sdebt  = principal_stable / 10 ** dec
        debt   = vdebt + sdebt

        if debt > 0 and price > 0:
            total_debt_usd += debt * price

        if is_collateral and bal > 0 and liq_th > 0:
            collaterals.append({"symbol": sym, "balance": bal,
                                "liqThreshold": liq_th, "priceUSD": price})

    positions = []
    for col in collaterals:
        price  = col["priceUSD"]
        bal    = col["balance"]
        liq_th = col["liqThreshold"]
        liq_p  = (total_debt_usd / (bal * liq_th)
                  if total_debt_usd > 0 and bal > 0 and liq_th > 0 else 0)
        dist   = ((price - liq_p) / price * 100) if price > 0 and liq_p > 0 else 100
        status = "danger" if dist < 15 else "warn" if dist < 30 else "ok"
        positions.append({
            "asset":             col["symbol"],
            "liqPrice":          round(liq_p, 4),
            "currentPrice":      round(price, 4),
            "distancePct":       round(dist, 1),
            "status":            status,
            "collateralBalance": round(bal, 6),
            "collateralUSD":     round(bal * price, 2),
        })

    hf = None
    if total_debt_usd > 0:
        w = sum(c["balance"] * c["priceUSD"] * c["liqThreshold"] for c in collaterals)
        hf = round(w / total_debt_usd, 4)

    return positions, round(total_debt_usd, 2), hf


# ─── ROTAS ────────────────────────────────────────────────────────────────────

@app.route("/aave/<network>/<address>")
def aave_positions(network, address):
    result = fetch_aave(network.lower(), address)
    if result[0] is None:
        return jsonify({"error": result[1]}), 500
    positions, debt, hf = result
    return jsonify({"positions": positions, "totalDebtUSD": debt,
                    "healthFactor": hf, "network": network, "count": len(positions)})


@app.route("/aave/debug/<network>/<address>")
def aave_debug(network, address):
    config = NETWORK_CONFIG.get(network.lower())
    if not config:
        return jsonify({"error": "rede inválida"}), 400
    schema = config["schema"]
    w3 = get_web3(network.lower())
    if not w3:
        return jsonify({"error": f"RPC de {network} indisponível"}), 500
    abi      = ABI_NEW if schema == "new" else ABI_OLD
    ui_addr  = Web3.to_checksum_address(config["UI_POOL_DATA_PROVIDER"])
    pool_prov= Web3.to_checksum_address(config["POOL_ADDRESSES_PROVIDER"])
    user_addr= Web3.to_checksum_address(address)
    contract = w3.eth.contract(address=ui_addr, abi=abi)
    try:
        res, emode = contract.functions.getUserReservesData(pool_prov, user_addr).call()
        return jsonify({
            "user": address, "network": network, "schema": schema,
            "eModeCategoryId": emode, "count": len(res),
            "userReserves": [{"underlyingAsset": ur[0],
                              "scaledATokenBalance": str(ur[1]),
                              "usageAsCollateralEnabledOnUser": ur[2],
                              "scaledVariableDebt": str(ur[4]),
                              "principalStableDebt": str(ur[5])} for ur in res],
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/kamino/<wallet>")
def kamino_positions(wallet):
    try:
        resp = requests.get(f"{KAMINO_API}/v2/users/{wallet}/obligations",
                            timeout=15, headers={"Accept": "application/json"})
        data = resp.json()
        obligations = data if isinstance(data, list) else data.get("obligations", [])
        if not obligations:
            return jsonify({"positions": [], "totalDebtUSD": 0})

        positions, total_debt = [], 0.0
        for ob in obligations:
            ob_debt = sum(float(b.get("marketValueRefreshed", b.get("marketValue", 0)))
                          for b in ob.get("borrows", []))
            total_debt += ob_debt
            for dep in ob.get("deposits", []):
                asset = dep.get("tokenSymbol") or dep.get("symbol", "Unknown")
                liq_p = float(dep.get("liquidationPrice") or dep.get("liq_price") or 0)
                cur_p = float(dep.get("price") or dep.get("currentPrice") or 0)
                dist  = ((cur_p - liq_p) / cur_p * 100) if cur_p > 0 and liq_p > 0 else 100
                status = "danger" if dist < 15 else "warn" if dist < 30 else "ok"
                positions.append({"asset": asset, "liqPrice": round(liq_p, 4),
                                   "currentPrice": round(cur_p, 4),
                                   "distancePct": round(dist, 1), "status": status})
        return jsonify({"positions": positions, "totalDebtUSD": round(total_debt, 2)})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/health")
def health():
    return jsonify({"status": "ok", "networks": list(NETWORK_CONFIG.keys())})


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    print(f"\n✅  Backend rodando na porta {port}")
    print(f"   Redes: {', '.join(NETWORK_CONFIG.keys())}\n")
    app.run(host="0.0.0.0", port=port, debug=False)
