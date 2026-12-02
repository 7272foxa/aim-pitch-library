"""Driver types: a fixed list of thesis themes (store growth, macro tailwind, mispricing, ...) so stocks pitched
for similar reasons can be found together. New AI pitch files name the types themselves; older pitches are
tagged by key words in each driver's title and detail. Editors can change the tags on the stock page."""
from __future__ import annotations

import re

# name -> key-word patterns (regex, matched on lower-case "title. detail")
THEMES: dict[str, list[str]] = {
    "Store / unit growth": [r"\bstores?\b", r"\bunit growth", r"\bnew (units|locations|restaurants|stores|clubs|branches)",
                            r"\bopenings?\b", r"\bfootprint", r"\bwhite ?space", r"\blocations?\b", r"\brestaurant count",
                            r"\bdoor count", r"\bbuild[- ]?out of (stores|units)"],
    "Same-store sales / demand recovery": [r"\bcomparable (store |restaurant )?sales", r"\bcomps?\b", r"\bsame[- ]store",
                                           r"\btraffic\b", r"\bdemand (recovery|rebound|inflection)", r"\b(refresh|upgrade|replacement) cycle",
                                           r"\bvolume (recovery|growth)", r"\bdestock(ing)? (ends|is ending|over)", r"\brestock",
                                           r"\brecovery in (demand|volumes|orders)", r"\bcyclical recovery"],
    "Macro tailwind": [r"\bmacro", r"\binterest rates?\b", r"\brate cuts?\b", r"\binflation", r"\bgdp\b", r"\bconsumer spending",
                       r"\bcurrency|\bfx\b|\bweaker dollar", r"\bhousing (market|starts|recovery)", r"\bcommodity prices?",
                       r"\boil prices?", r"\binfrastructure (bill|spending)", r"\bgovernment spending", r"\bstimulus",
                       r"\btariffs?\b", r"\breshoring|\bnearshoring", r"\beconomic (recovery|cycle)", r"\bcyclical (upturn|recovery)"],
    "Mispricing / valuation gap": [r"\bmispric", r"\bundervalu", r"\bdiscount to (peers|intrinsic|nav)", r"\bre-?rat",
                                   r"\bmultiple (expansion|re-?rating)", r"\bmarket (overlooks|misunderstands|is missing|underappreciates)",
                                   r"\bunderappreciat", r"\bcheap\b", r"\bvaluation (gap|disconnect)", r"\boverreact",
                                   r"\bsum[- ]of[- ](the[- ])?parts", r"\bhidden value", r"\bovershold|\boversold"],
    "New contracts / customers": [r"\bcontracts?\b", r"\bnew customers?", r"\bcustomer wins?", r"\bbacklog", r"\bbookings",
                                  r"\baward(ed|s)?\b", r"\bpartnerships?\b", r"\bdesign wins?", r"\bpipeline of (deals|projects)",
                                  r"\border book", r"\brfp", r"\bgovernment (contract|program)", r"\bwins? with"],
    "Revenue mix shift": [r"\bmix\b", r"\bmix shift", r"\brecurring revenue", r"\bsubscription", r"\bhigher[- ]margin (segment|products|services|business)",
                          r"\bservices (growth|revenue|attach)", r"\bsoftware (revenue|transition)", r"\bshift (toward|to) ",
                          r"\btransition to", r"\bpremium(ization)?\b", r"\bsaas\b"],
    "Margin expansion": [r"\bmargin (expansion|improvement|recovery|upside)", r"\bexpand(ing)? margins?", r"\boperating leverage",
                         r"\bcost (cuts|savings|reduction|discipline)", r"\befficienc", r"\brestructuring", r"\bautomation",
                         r"\bscale benefits", r"\bprocurement", r"\bmargins? (expand|improve)"],
    "New products / innovation": [r"\bnew products?", r"\bproduct (launch|cycle|pipeline|roadmap)", r"\blaunch", r"\binnovation",
                                  r"\br&d\b", r"\bnext[- ]gen", r"\bplatform\b", r"\bfda approv", r"\bclinical", r"\bdrug pipeline",
                                  r"\btechnology (lead|advantage)"],
    "Market share gains": [r"\bmarket share", r"\bshare gains?", r"\btak(e|ing) share", r"\bgain(ing)? share", r"\bcompetitive (position|advantage|moat)",
                           r"\bmoat\b", r"\bconsolidat"],
    "Pricing power": [r"\bpricing (power|actions|increases?)", r"\bprice (increases?|hikes?)", r"\braise prices",
                      r"\bpass(ing)? (through|on) (costs|price)"],
    "M&A / corporate action": [r"\bacquisitions?\b", r"\bacquir", r"\bmerger", r"\bm&a\b", r"\bspin[- ]?off", r"\bdivest",
                               r"\btakeover", r"\bactivist", r"\bstrategic (review|alternatives)", r"\bbolt[- ]on"],
    "Capital returns / balance sheet": [r"\bbuybacks?", r"\brepurchas", r"\bdividends?", r"\bdeleverag", r"\bdebt (paydown|reduction)",
                                        r"\bfree cash flow", r"\bcapital (return|allocation)", r"\bbalance sheet"],
    "Geographic expansion": [r"\binternational (expansion|growth|markets)", r"\bnew (markets|regions|countries|geographies)",
                             r"\bexpan(d|sion) (into|in) (asia|europe|china|india|latin|the us|north america|emerging)", r"\bemerging markets",
                             r"\boverseas"],
    "Secular industry trend": [r"\bsecular", r"\bai\b|\bartificial intelligence", r"\bdata ?cent(er|re)s?", r"\bcloud\b", r"\bdigital",
                               r"\belectrification|\bev\b|\belectric vehicles?", r"\benergy transition|\brenewable", r"\baging population",
                               r"\be-?commerce", r"\badoption", r"\bpenetration", r"\bstructural (growth|demand)", r"\bdemographic"],
    "Turnaround / new management": [r"\bturnaround", r"\bnew (ceo|management|leadership|cfo)", r"\bmanagement (change|team)",
                                    r"\bself[- ]help", r"\bfix(ing)? the", r"\brecovery plan", r"\bstrategic plan", r"\btransformation"],
}
NAMES = list(THEMES)

# risk types, same idea
RISK_THEMES: dict[str, list[str]] = {
    "Competition": [r"\bcompeti", r"\brivals?\b", r"\bnew entrants?", r"\bprice war", r"\bmarket share loss", r"\blose share",
                    r"\bdisrupt", r"\bcommoditi", r"\bsubstitut"],
    "Macro / demand slowdown": [r"\bmacro", r"\brecession", r"\bslowdown", r"\bconsumer (spending|weakness|pullback)", r"\bdemand (weakness|slowdown|softness)",
                                r"\binterest rates?", r"\binflation", r"\bcyclical", r"\beconomic", r"\bunemployment", r"\bhousing"],
    "Execution / management": [r"\bexecution", r"\bexecute", r"\bmanagement", r"\bintegration", r"\bdelays?\b", r"\bcost overruns?",
                               r"\bramp", r"\bturnaround (fails|risk)", r"\bkey person", r"\bceo\b", r"\bsuccession"],
    "Valuation": [r"\bvaluation", r"\bmultiple (compression|contraction)", r"\bpriced in", r"\bexpensive", r"\bpremium (multiple|valuation)",
                  r"\bde-?rat"],
    "Regulation / legal": [r"\bregulat", r"\blegal\b", r"\blitigation", r"\blawsuits?", r"\bantitrust", r"\bfda\b", r"\bgovernment",
                           r"\bpolicy", r"\bcompliance", r"\blicen[cs]", r"\breimbursement", r"\bsanctions?"],
    "Customer / supplier concentration": [r"\bconcentration", r"\blargest customers?", r"\bkey customers?", r"\bsingle (customer|supplier)",
                                          r"\bdependence on", r"\breliance on", r"\bcustomer loss", r"\bcontract (loss|renewal)"],
    "Input costs / margins": [r"\binput costs?", r"\braw materials?", r"\bcommodity", r"\blabor (costs?|shortage|inflation)", r"\bwage",
                              r"\bfood costs?", r"\bfreight", r"\bmargin (pressure|compression|squeeze)", r"\bsqueez", r"\bcosts? (rise|increase|inflation)"],
    "Debt / liquidity": [r"\bdebt\b", r"\bleverage", r"\bliquidity", r"\brefinanc", r"\bcovenant", r"\bcredit (rating|risk)", r"\bdilution",
                         r"\bcash burn", r"\bbalance sheet"],
    "Currency / geopolitical": [r"\bcurrency", r"\bfx\b", r"\bexchange rates?", r"\bgeopolit", r"\btariffs?", r"\btrade war", r"\bchina\b",
                                r"\bwar\b", r"\bpolitical", r"\bemerging market"],
    "Technology / product": [r"\btechnolog", r"\bobsole", r"\bproduct (failure|recall|cycle)", r"\brecall", r"\bcyber", r"\bclinical (trial|failure)",
                             r"\bpipeline (risk|failure)", r"\bpatent"],
    "Supply chain": [r"\bsupply chain", r"\bsuppl(y|ier) (disruption|shortage|risk)", r"\bshortages?", r"\bsourcing", r"\binventory"],
    "ESG / reputation": [r"\besg\b", r"\breputation", r"\bclimate", r"\benvironmental", r"\bscandal", r"\bbrand (damage|risk)", r"\bfood safety"],
}
RISK_NAMES = list(RISK_THEMES)
_RX = {n: [re.compile(p) for p in pats] for n, pats in THEMES.items()}
_RRX = {n: [re.compile(p) for p in pats] for n, pats in RISK_THEMES.items()}
_TITLE_WEIGHT = 2


def classify(title: str | None, detail: str | None = None, max_n: int = 3, kind: str = "driver") -> list[str]:
    """The best-fitting driver (or risk) types for an item, by key words (title counts double)."""
    t, d = (title or "").lower(), (detail or "").lower()
    rx, names = (_RRX, RISK_NAMES) if kind == "risk" else (_RX, NAMES)
    scored = []
    for n, rxs in rx.items():
        sc = sum(_TITLE_WEIGHT for r in rxs if r.search(t)) + sum(1 for r in rxs if r.search(d))
        if sc:
            scored.append((sc, -names.index(n), n))
    scored.sort(reverse=True)
    return [n for _, _, n in scored[:max_n]]


def _key(s: str) -> str:
    return re.sub(r"[^a-z]+", "", s.lower())


_ALIASES = {_key(n): n for n in NAMES}
_ALIASES.update({_key(n.split(" / ")[0]): n for n in NAMES})
_ALIASES.update({_key(a): n for a, n in [
    ("store growth", "Store / unit growth"), ("unit growth", "Store / unit growth"), ("macro", "Macro tailwind"),
    ("macro benefits", "Macro tailwind"), ("mispricing", "Mispricing / valuation gap"), ("valuation", "Mispricing / valuation gap"),
    ("new contracts", "New contracts / customers"), ("contracts", "New contracts / customers"), ("revenue mix", "Revenue mix shift"),
    ("mix shift", "Revenue mix shift"), ("margins", "Margin expansion"), ("innovation", "New products / innovation"),
    ("new products", "New products / innovation"), ("market share", "Market share gains"), ("m&a", "M&A / corporate action"),
    ("capital returns", "Capital returns / balance sheet"), ("turnaround", "Turnaround / new management"),
    ("secular trend", "Secular industry trend"), ("same store sales", "Same-store sales / demand recovery"),
    ("comps", "Same-store sales / demand recovery"), ("demand recovery", "Same-store sales / demand recovery")]})


_RALIASES = {_key(n): n for n in RISK_NAMES}
_RALIASES.update({_key(n.split(" / ")[0]): n for n in RISK_NAMES})
_RALIASES.update({_key(a): n for a, n in [("macro", "Macro / demand slowdown"), ("execution", "Execution / management"),
    ("regulation", "Regulation / legal"), ("regulatory", "Regulation / legal"), ("concentration", "Customer / supplier concentration"),
    ("customer concentration", "Customer / supplier concentration"), ("input costs", "Input costs / margins"),
    ("debt", "Debt / liquidity"), ("leverage", "Debt / liquidity"), ("fx", "Currency / geopolitical"), ("currency", "Currency / geopolitical"),
    ("geopolitical", "Currency / geopolitical"), ("technology", "Technology / product"), ("esg", "ESG / reputation")]})


def norm(values, kind: str = "driver") -> list[str]:
    """Map what a chatbot or editor wrote to the fixed list; unknown names are dropped."""
    if isinstance(values, str):
        values = re.split(r"\s*[;,]\s*", values)
    aliases = _RALIASES if kind == "risk" else _ALIASES
    out = []
    for v in values or []:
        n = aliases.get(_key(str(v)))
        if n and n not in out:
            out.append(n)
    return out


def join(names: list[str]) -> str:
    return "; ".join(names)


def split(stored: str | None) -> list[str]:
    return [x for x in (stored or "").split("; ") if x]
