"""Investor Lens — deterministic persona-style reads over DSE facts.

This borrows the useful part of the ai-hedge-fund idea: different investment styles read the same
stock differently. It deliberately does not emit buy/sell calls, target prices, or a single final
rating. Each lens is a grounded interpretation of the persisted DSE analytics row.
"""

from __future__ import annotations

from pydantic import BaseModel


class InvestorLensCheck(BaseModel):
    label: str
    expected: str
    actual: str
    status: str  # pass | watch | fail | na


class InvestorLens(BaseModel):
    key: str
    name: str
    persona: str
    verdict: str  # supportive | mixed | caution | thin_data
    score: int | None
    summary: str
    points: list[str]
    checks: list[InvestorLensCheck]
    watch_next: list[str]


class InvestorLensResponse(BaseModel):
    code: str
    as_of_date: str
    headline: str
    lenses: list[InvestorLens]
    disclaimer: str


_DISCLAIMER = {
    "en": (
        "Investor Lens shows how different investing styles read the same DSE facts. It is not a "
        "recommendation, price target, or trading signal."
    ),
    "bn": (
        "Investor Lens একই DSE তথ্যকে ভিন্ন বিনিয়োগ-স্টাইল কীভাবে পড়ে তা দেখায়। এটি সুপারিশ, "
        "দাম লক্ষ্যমাত্রা বা ট্রেডিং সিগন্যাল নয়।"
    ),
}


def _clamp10(x: float) -> int:
    return int(max(0, min(10, round(x))))


def _verdict(score: int | None, *, risk: bool = False) -> str:
    if score is None:
        return "thin_data"
    if risk:
        return "supportive" if score >= 7 else "mixed" if score >= 4 else "caution"
    return "supportive" if score >= 7 else "mixed" if score >= 4 else "caution"


def _fmt_pct(v: float | None, suffix: str = "%") -> str:
    return "—" if v is None else f"{v:.1f}{suffix}"


def _fmt_x(v: float | None) -> str:
    return "—" if v is None else f"{v:.1f}x"


def _fmt_tk_mn(v: float | None) -> str:
    if v is None:
        return "—"
    if v >= 10:
        return f"৳{v / 10:.1f}cr"
    return f"৳{v:.1f}mn"


def _check(label: str, expected: str, actual: str, status: str) -> InvestorLensCheck:
    return InvestorLensCheck(label=label, expected=expected, actual=actual, status=status)


def _status_numeric(
    value: float | None,
    *,
    pass_if: bool | None = None,
    watch_if: bool | None = None,
) -> str:
    if value is None:
        return "na"
    if pass_if:
        return "pass"
    if watch_if:
        return "watch"
    return "fail"


def _status_bool(value: bool | None, *, warn_on_false: bool = True) -> str:
    if value is None:
        return "na"
    if value:
        return "pass"
    return "watch" if warn_on_false else "fail"


def _headline(lenses: list[InvestorLens], bn: bool) -> str:
    supportive = [lens.name for lens in lenses if lens.verdict == "supportive"]
    cautions = [lens.name for lens in lenses if lens.verdict == "caution"]
    if bn:
        if supportive and cautions:
            return f"সবচেয়ে সহায়ক: {supportive[0]} · সতর্কতা: {cautions[0]}"
        if supportive:
            return f"সবচেয়ে সহায়ক লেন্স: {supportive[0]}"
        if cautions:
            return f"প্রধান সতর্কতার লেন্স: {cautions[0]}"
        return "ডেটা মিশ্র — একাধিক লেন্স মিলিয়ে পড়ুন।"
    if supportive and cautions:
        return f"Best-supported: {supportive[0]} · Main caution: {cautions[0]}"
    if supportive:
        return f"Best-supported lens: {supportive[0]}"
    if cautions:
        return f"Main caution lens: {cautions[0]}"
    return "Mixed data — read across lenses, not from one score."


def _graham(
    *,
    bn: bool,
    pe_ratio: float | None,
    pb_ratio: float | None,
    pe_vs_sector: float | None,
    roe: float | None,
    dividend_yield: float | None,
) -> InvestorLens:
    score: float | None = None
    if pe_vs_sector is not None or pe_ratio is not None or pb_ratio is not None:
        score = 5.0
        if pe_vs_sector is not None:
            score += 2 if pe_vs_sector < 0.75 else 1 if pe_vs_sector < 0.95 else -2 if pe_vs_sector > 1.25 else 0
        if pe_ratio is not None and pe_ratio > 0:
            score += 1 if pe_ratio <= 12 else -2 if pe_ratio > 25 else 0
        if pb_ratio is not None:
            score += 1 if pb_ratio < 1.2 else -1 if pb_ratio > 3 else 0
        if roe is not None and roe <= 0:
            score -= 2
        if dividend_yield is not None and dividend_yield >= 3:
            score += 1

    s = _clamp10(score) if score is not None else None
    if bn:
        summary = "খাতের তুলনায় দাম কতটা যুক্তিযুক্ত এবং আয়ের সাপোর্ট আছে কি না — এই লেন্স তা দেখে।"
        points = [
            f"P/E vs sector: {_fmt_x(pe_vs_sector)}",
            f"P/E {_fmt_x(pe_ratio)} · P/B {_fmt_x(pb_ratio)}",
            f"ROE {_fmt_pct(roe)} · dividend yield {_fmt_pct(dividend_yield)}",
        ]
        watch_next = ["সর্বশেষ EPS", "খাতের P/E", "ঋণ/লোন", "ডিভিডেন্ড টেকসই কি না"]
    else:
        summary = "Checks whether valuation is reasonable versus sector peers and backed by earnings quality."
        points = [
            f"P/E vs sector: {_fmt_x(pe_vs_sector)}",
            f"P/E {_fmt_x(pe_ratio)} · P/B {_fmt_x(pb_ratio)}",
            f"ROE {_fmt_pct(roe)} · dividend yield {_fmt_pct(dividend_yield)}",
        ]
        watch_next = ["Latest EPS", "Sector P/E", "Debt/loans", "Dividend sustainability"]

    checks = [
        _check(
            "Sector value" if not bn else "খাতের তুলনা",
            "P/E ≤ 0.80x sector" if not bn else "খাতের P/E-এর 0.80x বা কম",
            _fmt_x(pe_vs_sector),
            _status_numeric(
                pe_vs_sector,
                pass_if=pe_vs_sector is not None and pe_vs_sector <= 0.8,
                watch_if=pe_vs_sector is not None and pe_vs_sector <= 1.0,
            ),
        ),
        _check(
            "P/E",
            "Positive, preferably ≤ 12x" if not bn else "পজিটিভ, ideally 12x বা কম",
            _fmt_x(pe_ratio),
            _status_numeric(
                pe_ratio,
                pass_if=pe_ratio is not None and 0 < pe_ratio <= 12,
                watch_if=pe_ratio is not None and 0 < pe_ratio <= 25,
            ),
        ),
        _check(
            "P/B",
            "≤ 1.5x preferred; >3x stretched"
            if not bn
            else "1.5x বা কম ভালো; 3x-এর বেশি দামি",
            _fmt_x(pb_ratio),
            _status_numeric(
                pb_ratio,
                pass_if=pb_ratio is not None and pb_ratio <= 1.5,
                watch_if=pb_ratio is not None and pb_ratio <= 3,
            ),
        ),
        _check(
            "ROE",
            ">0%, ideally ≥10%" if not bn else "0%-এর বেশি, ideally 10%+",
            _fmt_pct(roe),
            _status_numeric(
                roe,
                pass_if=roe is not None and roe >= 10,
                watch_if=roe is not None and roe > 0,
            ),
        ),
    ]

    return InvestorLens(
        key="graham_value",
        name="Graham Value",
        persona="Margin-of-safety value read",
        verdict=_verdict(s),
        score=s,
        summary=summary,
        points=points,
        checks=checks,
        watch_next=watch_next,
    )


def _buffett(
    *,
    bn: bool,
    roe: float | None,
    eps_growth_yoy: float | None,
    dividend_yield: float | None,
    above_sma_200: bool | None,
) -> InvestorLens:
    if roe is None and eps_growth_yoy is None:
        s = None
    else:
        score = 5.0
        if roe is not None:
            score += 3 if roe >= 20 else 2 if roe >= 15 else 1 if roe >= 10 else -3 if roe <= 0 else -1
        if eps_growth_yoy is not None:
            score += 2 if eps_growth_yoy >= 15 else 1 if eps_growth_yoy > 0 else -2 if eps_growth_yoy < -20 else -1
        if dividend_yield is not None and dividend_yield > 0:
            score += 1
        if above_sma_200 is False:
            score -= 1
        s = _clamp10(score)

    if bn:
        summary = "ব্যবসার মান, লাভজনকতা ও স্থায়িত্বের দিক থেকে কোম্পানিটা কতটা শক্ত — এই লেন্স তা দেখে।"
        trend = "200DMA-এর উপরে" if above_sma_200 else "200DMA-এর নিচে" if above_sma_200 is False else "দীর্ঘমেয়াদি ট্রেন্ড অজানা"
        points = [f"ROE {_fmt_pct(roe)}", f"EPS growth {_fmt_pct(eps_growth_yoy)}", trend]
        watch_next = ["৫ বছরের EPS ধারাবাহিকতা", "মার্জিন/লোন", "ডিভিডেন্ড ইতিহাস", "ব্যবসার moat"]
    else:
        summary = "Looks for business quality: durable profitability, steady earnings, and staying power."
        trend = "Above 200-DMA" if above_sma_200 else "Below 200-DMA" if above_sma_200 is False else "Long-term trend unknown"
        points = [f"ROE {_fmt_pct(roe)}", f"EPS growth {_fmt_pct(eps_growth_yoy)}", trend]
        watch_next = ["5-year EPS consistency", "Margins/loans", "Dividend history", "Business moat"]

    checks = [
        _check(
            "ROE",
            "≥15% good; ≥20% strong" if not bn else "15%+ ভালো; 20%+ শক্ত",
            _fmt_pct(roe),
            _status_numeric(
                roe,
                pass_if=roe is not None and roe >= 15,
                watch_if=roe is not None and roe >= 10,
            ),
        ),
        _check(
            "EPS growth",
            "≥0%, ideally ≥15%" if not bn else "0%+, ideally 15%+",
            _fmt_pct(eps_growth_yoy),
            _status_numeric(
                eps_growth_yoy,
                pass_if=eps_growth_yoy is not None and eps_growth_yoy >= 0,
                watch_if=eps_growth_yoy is not None and eps_growth_yoy > -20,
            ),
        ),
        _check(
            "Long trend" if not bn else "দীর্ঘ ট্রেন্ড",
            "Above 200DMA preferred" if not bn else "200DMA-এর উপরে থাকা ভালো",
            trend,
            _status_bool(above_sma_200),
        ),
        _check(
            "Dividend" if not bn else "ডিভিডেন্ড",
            "Optional bonus, not required" if not bn else "বোনাস পয়েন্ট, বাধ্যতামূলক নয়",
            _fmt_pct(dividend_yield),
            "na"
            if dividend_yield is None
            else "pass"
            if dividend_yield > 0
            else "watch",
        ),
    ]

    return InvestorLens(
        key="buffett_quality",
        name="Buffett/Munger Quality",
        persona="Quality business read",
        verdict=_verdict(s),
        score=s,
        summary=summary,
        points=points,
        checks=checks,
        watch_next=watch_next,
    )


def _technical(
    *,
    bn: bool,
    above_sma_50: bool | None,
    above_sma_200: bool | None,
    mom_12_1: float | None,
    rsi_14: float | None,
    relative_volume: float | None,
    pct_from_52w_high: float | None,
) -> InvestorLens:
    if above_sma_50 is None and above_sma_200 is None and mom_12_1 is None and rsi_14 is None:
        s = None
    else:
        score = 5.0
        score += 1.5 if above_sma_50 is True else -1 if above_sma_50 is False else 0
        score += 2 if above_sma_200 is True else -2 if above_sma_200 is False else 0
        if mom_12_1 is not None:
            score += 2 if mom_12_1 >= 40 else 1 if mom_12_1 > 0 else -1
        if rsi_14 is not None:
            score += 1 if 45 <= rsi_14 <= 70 else -1 if rsi_14 > 80 or rsi_14 < 30 else 0
        if relative_volume is not None and relative_volume >= 1.5:
            score += 1
        if pct_from_52w_high is not None and pct_from_52w_high > -2 and rsi_14 and rsi_14 > 75:
            score -= 1
        s = _clamp10(score)

    if bn:
        summary = "চার্ট, ট্রেন্ড, ভলিউম ও RSI দিয়ে ট্রেডাররা এখনকার অবস্থান কীভাবে পড়বে — এই লেন্স তা দেখায়।"
        trend = (
            f"50DMA {'উপরে' if above_sma_50 else 'নিচে' if above_sma_50 is False else 'অজানা'} · "
            f"200DMA {'উপরে' if above_sma_200 else 'নিচে' if above_sma_200 is False else 'অজানা'}"
        )
        points = [trend, f"12m momentum {_fmt_pct(mom_12_1)} · RSI {_fmt_pct(rsi_14, '')}", f"Volume {_fmt_x(relative_volume)} normal"]
        watch_next = ["সাপোর্ট/রেজিস্ট্যান্স", "ভলিউম টিকে আছে কি না", "RSI অতিরিক্ত গরম কি না"]
    else:
        summary = "Reads the chart setup: trend, momentum, volume confirmation, and short-term stretch."
        trend = (
            f"50-DMA {'above' if above_sma_50 else 'below' if above_sma_50 is False else 'unknown'} · "
            f"200-DMA {'above' if above_sma_200 else 'below' if above_sma_200 is False else 'unknown'}"
        )
        points = [trend, f"12m momentum {_fmt_pct(mom_12_1)} · RSI {_fmt_pct(rsi_14, '')}", f"Volume {_fmt_x(relative_volume)} normal"]
        watch_next = ["Support/resistance", "Volume persistence", "Whether RSI is overheated"]

    checks = [
        _check(
            "50DMA trend" if not bn else "50DMA ট্রেন্ড",
            "Price above 50DMA" if not bn else "দাম 50DMA-এর উপরে",
            "Above" if above_sma_50 else "Below" if above_sma_50 is False else "Unknown",
            _status_bool(above_sma_50),
        ),
        _check(
            "200DMA trend" if not bn else "200DMA ট্রেন্ড",
            "Price above 200DMA" if not bn else "দাম 200DMA-এর উপরে",
            "Above" if above_sma_200 else "Below" if above_sma_200 is False else "Unknown",
            _status_bool(above_sma_200),
        ),
        _check(
            "12M momentum",
            "Positive, ≥40% strong" if not bn else "পজিটিভ, 40%+ শক্ত",
            _fmt_pct(mom_12_1),
            _status_numeric(
                mom_12_1,
                pass_if=mom_12_1 is not None and mom_12_1 >= 40,
                watch_if=mom_12_1 is not None and mom_12_1 > 0,
            ),
        ),
        _check(
            "RSI",
            "45-70 healthy; >80 hot" if not bn else "45-70 healthy; 80+ গরম",
            _fmt_pct(rsi_14, ""),
            _status_numeric(
                rsi_14,
                pass_if=rsi_14 is not None and 45 <= rsi_14 <= 70,
                watch_if=rsi_14 is not None and 30 <= rsi_14 <= 80,
            ),
        ),
        _check(
            "Volume" if not bn else "ভলিউম",
            "≥1.5x normal confirms" if not bn else "স্বাভাবিকের 1.5x+ হলে confirmation",
            f"{_fmt_x(relative_volume)} normal",
            _status_numeric(
                relative_volume,
                pass_if=relative_volume is not None and relative_volume >= 1.5,
                watch_if=relative_volume is not None and relative_volume >= 1.0,
            ),
        ),
    ]

    return InvestorLens(
        key="technical_trader",
        name="Technical Trader",
        persona="Price-action read",
        verdict=_verdict(s),
        score=s,
        summary=summary,
        points=points,
        checks=checks,
        watch_next=watch_next,
    )


def _smart_money(
    *,
    bn: bool,
    institute_delta: float | None,
    foreign_delta: float | None,
    institute_pct: float | None,
    foreign_pct: float | None,
    cmf_20: float | None,
) -> InvestorLens:
    if institute_delta is None and foreign_delta is None and cmf_20 is None:
        s = None
    else:
        total = (institute_delta or 0) + (foreign_delta or 0)
        score = 5.0
        score += 3 if total >= 2 else 1 if total > 0 else -2 if total <= -2 else -1 if total < 0 else 0
        if institute_delta is not None and institute_delta > 0 and foreign_delta is not None and foreign_delta > 0:
            score += 1
        if cmf_20 is not None:
            score += 1 if cmf_20 > 0.1 else -1 if cmf_20 < -0.1 else 0
        s = _clamp10(score)

    if bn:
        summary = "প্রতিষ্ঠান/বিদেশি মালিকানা ও মানি-ফ্লো দেখে বড় অংশগ্রহণকারীদের আচরণ বোঝার চেষ্টা করে।"
        points = [
            f"Institutions {_fmt_pct(institute_pct)} ({_fmt_pct(institute_delta, ' pp')})",
            f"Foreign {_fmt_pct(foreign_pct)} ({_fmt_pct(foreign_delta, ' pp')})",
            f"Chaikin money flow {_fmt_pct(cmf_20, '')}",
        ]
        watch_next = ["নতুন shareholding disclosure", "CMF/OBV", "দাম না বাড়িয়ে ভলিউম জমছে কি না"]
    else:
        summary = "Checks whether institutional/foreign ownership and money flow support the story."
        points = [
            f"Institutions {_fmt_pct(institute_pct)} ({_fmt_pct(institute_delta, ' pp')})",
            f"Foreign {_fmt_pct(foreign_pct)} ({_fmt_pct(foreign_delta, ' pp')})",
            f"Chaikin money flow {_fmt_pct(cmf_20, '')}",
        ]
        watch_next = ["Next shareholding disclosure", "CMF/OBV", "Volume building without price chase"]

    total_delta = (institute_delta or 0) + (foreign_delta or 0)
    total_status = (
        "na"
        if institute_delta is None and foreign_delta is None
        else "pass"
        if total_delta >= 2
        else "watch"
        if total_delta > 0
        else "fail"
    )
    checks = [
        _check(
            "Institution change" if not bn else "প্রতিষ্ঠান পরিবর্তন",
            "Stake change > 0 pp" if not bn else "stake change 0 pp-এর বেশি",
            _fmt_pct(institute_delta, " pp"),
            _status_numeric(
                institute_delta,
                pass_if=institute_delta is not None and institute_delta > 0,
                watch_if=institute_delta is not None and institute_delta == 0,
            ),
        ),
        _check(
            "Foreign change" if not bn else "বিদেশি পরিবর্তন",
            "Stake change > 0 pp" if not bn else "stake change 0 pp-এর বেশি",
            _fmt_pct(foreign_delta, " pp"),
            _status_numeric(
                foreign_delta,
                pass_if=foreign_delta is not None and foreign_delta > 0,
                watch_if=foreign_delta is not None and foreign_delta == 0,
            ),
        ),
        _check(
            "Combined flow" if not bn else "মোট ফ্লো",
            "+2 pp strong; >0 supportive" if not bn else "+2 pp শক্ত; 0-এর বেশি সহায়ক",
            "—" if total_status == "na" else _fmt_pct(total_delta, " pp"),
            total_status,
        ),
        _check(
            "CMF",
            ">0.10 accumulation" if not bn else "0.10-এর বেশি accumulation",
            _fmt_pct(cmf_20, ""),
            _status_numeric(
                cmf_20,
                pass_if=cmf_20 is not None and cmf_20 > 0.1,
                watch_if=cmf_20 is not None and cmf_20 >= -0.1,
            ),
        ),
    ]

    return InvestorLens(
        key="smart_money",
        name="Smart Money",
        persona="Ownership-flow read",
        verdict=_verdict(s),
        score=s,
        summary=summary,
        points=points,
        checks=checks,
        watch_next=watch_next,
    )


def _taleb_risk(
    *,
    bn: bool,
    category: str | None,
    adtv_mn: float | None,
    free_float_cap_mn: float | None,
    volatility: float | None,
    today_change_pct: float | None,
) -> InvestorLens:
    score = 8.0
    if category == "Z":
        score -= 3
    if adtv_mn is None:
        score -= 1
    elif adtv_mn < 2:
        score -= 3
    elif adtv_mn < 5:
        score -= 2
    elif adtv_mn < 10:
        score -= 1
    if free_float_cap_mn is not None and free_float_cap_mn < 100:
        score -= 1
    if volatility is not None:
        score -= 2 if volatility >= 80 else 1 if volatility >= 50 else 0
    if today_change_pct is not None and abs(today_change_pct) >= 9.7:
        score -= 2
    s = _clamp10(score)
    order_guide = adtv_mn * 0.05 if adtv_mn is not None else None

    if bn:
        summary = "ভুল হলে বের হওয়া কতটা কঠিন হতে পারে — লিকুইডিটি, ভোলাটিলিটি ও ক্যাটাগরি দিয়ে তা পড়ে।"
        points = [
            f"Category {category or '—'}",
            f"ADTV {_fmt_tk_mn(adtv_mn)} · rough 5% order guide {_fmt_tk_mn(order_guide)}",
            f"Volatility {_fmt_pct(volatility)} · today {_fmt_pct(today_change_pct)}",
        ]
        watch_next = ["বিড-আস্ক স্প্রেড", "অর্ডার সাইজ", "সার্কিট/হল্ট", "নিজের stop-loss"]
    else:
        summary = "Focuses on fragility: exit risk, volatility, category risk, and whether orders can move price."
        points = [
            f"Category {category or '—'}",
            f"ADTV {_fmt_tk_mn(adtv_mn)} · rough 5% order guide {_fmt_tk_mn(order_guide)}",
            f"Volatility {_fmt_pct(volatility)} · today {_fmt_pct(today_change_pct)}",
        ]
        watch_next = ["Bid-ask spread", "Order size", "Circuit/halt risk", "Your stop-loss"]

    checks = [
        _check(
            "Category" if not bn else "ক্যাটাগরি",
            "Avoid Z category" if not bn else "Z category এড়ানো ভালো",
            category or "—",
            "fail" if category == "Z" else "pass" if category else "na",
        ),
        _check(
            "ADTV",
            "≥৳10mn tradeable; ≥৳50mn deep"
            if not bn
            else "৳10mn+ লেনদেনযোগ্য; ৳50mn+ গভীর",
            _fmt_tk_mn(adtv_mn),
            _status_numeric(
                adtv_mn,
                pass_if=adtv_mn is not None and adtv_mn >= 10,
                watch_if=adtv_mn is not None and adtv_mn >= 5,
            ),
        ),
        _check(
            "Order guide" if not bn else "অর্ডার গাইড",
            "Keep own order near/below 5% ADTV"
            if not bn
            else "নিজের অর্ডার 5% ADTV-এর কাছাকাছি/নিচে রাখা ভালো",
            _fmt_tk_mn(order_guide),
            "na" if order_guide is None else "pass",
        ),
        _check(
            "Volatility" if not bn else "ভোলাটিলিটি",
            "<50% preferred; ≥80% fragile" if not bn else "50%-এর নিচে ভালো; 80%+ fragile",
            _fmt_pct(volatility),
            _status_numeric(
                volatility,
                pass_if=volatility is not None and volatility < 50,
                watch_if=volatility is not None and volatility < 80,
            ),
        ),
        _check(
            "Free-float cap" if not bn else "ফ্রি-ফ্লোট ক্যাপ",
            "≥৳100mn preferred" if not bn else "৳100mn+ ভালো",
            _fmt_tk_mn(free_float_cap_mn),
            _status_numeric(
                free_float_cap_mn,
                pass_if=free_float_cap_mn is not None and free_float_cap_mn >= 100,
                watch_if=free_float_cap_mn is None,
            ),
        ),
    ]

    return InvestorLens(
        key="taleb_risk",
        name="Taleb Risk",
        persona="Downside and exit-risk read",
        verdict=_verdict(s, risk=True),
        score=s,
        summary=summary,
        points=points,
        checks=checks,
        watch_next=watch_next,
    )


def build_investor_lens(
    *,
    code: str,
    as_of_date: str,
    locale: str = "en",
    category: str | None = None,
    pe_ratio: float | None = None,
    pb_ratio: float | None = None,
    pe_vs_sector: float | None = None,
    roe: float | None = None,
    eps_growth_yoy: float | None = None,
    dividend_yield: float | None = None,
    above_sma_50: bool | None = None,
    above_sma_200: bool | None = None,
    mom_12_1: float | None = None,
    rsi_14: float | None = None,
    relative_volume: float | None = None,
    pct_from_52w_high: float | None = None,
    institute_pct: float | None = None,
    foreign_pct: float | None = None,
    institute_delta: float | None = None,
    foreign_delta: float | None = None,
    cmf_20: float | None = None,
    adtv_mn: float | None = None,
    free_float_cap_mn: float | None = None,
    volatility: float | None = None,
    today_change_pct: float | None = None,
) -> InvestorLensResponse:
    """Build the five best-fit DSE lenses for a symbol."""
    bn = locale == "bn"
    lenses = [
        _graham(
            bn=bn,
            pe_ratio=pe_ratio,
            pb_ratio=pb_ratio,
            pe_vs_sector=pe_vs_sector,
            roe=roe,
            dividend_yield=dividend_yield,
        ),
        _buffett(
            bn=bn,
            roe=roe,
            eps_growth_yoy=eps_growth_yoy,
            dividend_yield=dividend_yield,
            above_sma_200=above_sma_200,
        ),
        _technical(
            bn=bn,
            above_sma_50=above_sma_50,
            above_sma_200=above_sma_200,
            mom_12_1=mom_12_1,
            rsi_14=rsi_14,
            relative_volume=relative_volume,
            pct_from_52w_high=pct_from_52w_high,
        ),
        _smart_money(
            bn=bn,
            institute_delta=institute_delta,
            foreign_delta=foreign_delta,
            institute_pct=institute_pct,
            foreign_pct=foreign_pct,
            cmf_20=cmf_20,
        ),
        _taleb_risk(
            bn=bn,
            category=category,
            adtv_mn=adtv_mn,
            free_float_cap_mn=free_float_cap_mn,
            volatility=volatility,
            today_change_pct=today_change_pct,
        ),
    ]
    return InvestorLensResponse(
        code=code,
        as_of_date=as_of_date,
        headline=_headline(lenses, bn),
        lenses=lenses,
        disclaimer=_DISCLAIMER["bn" if bn else "en"],
    )
