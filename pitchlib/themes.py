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
_RX = {n: [re.compile(p) for p in pats] for n, pats in THEMES.items()}
_TITLE_WEIGHT = 2


def classify(title: str | None, detail: str | None = None, max_n: int = 3) -> list[str]:
    """The best-fitting driver types for a driver, by key words (title counts double)."""
    t, d = (title or "").lower(), (detail or "").lower()
    scored = []
    for n, rxs in _RX.items():
        sc = sum(_TITLE_WEIGHT for r in rxs if r.search(t)) + sum(1 for r in rxs if r.search(d))
        if sc:
            scored.append((sc, -NAMES.index(n), n))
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


def norm(values) -> list[str]:
    """Map what a chatbot or editor wrote to the fixed list; unknown names are dropped."""
    if isinstance(values, str):
        values = re.split(r"\s*[;,]\s*", values)
    out = []
    for v in values or []:
        n = _ALIASES.get(_key(str(v)))
        if n and n not in out:
            out.append(n)
    return out


def join(names: list[str]) -> str:
    return "; ".join(names)


def split(stored: str | None) -> list[str]:
    return [x for x in (stored or "").split("; ") if x]
