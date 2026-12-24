"""The formulas of the finance part and where they come from: the one place the screen, the MCP tools and the docs read.

A reference says what was seen of it. ``opened``: its text was read, and ``supports`` says what it states. ``record``: only its bibliographic record was
confirmed, so nothing is claimed about its content. A formula without a source has ``no_reference`` with the reason it is used.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # project_finance imports this file
    from backend.market.companies.project_finance.inputs import Setup

DEFINITION, PRACTICE, ASSUMPTION = "definition", "practice", "assumption"
OPENED, RECORD = "opened", "record"
_UNREAD = "Only the bibliographic record was confirmed; the text was not read. Listed for further reading, not as support."

#: Checked on 2026-12-23.
SOURCES: dict[str, dict[str, Any]] = {
    "bcbs2005": {"authors": "Basel Committee on Banking Supervision", "year": 2005, "title": "An Explanatory Note on the Basel II IRB Risk Weight Functions",
                 "in": "Bank for International Settlements", "url": "https://www.bis.org/publications/explanatory-note-basel-ii-irb-risk-weight-functions.pdf", "seen": OPENED},
    "cre35": {"authors": "Basel Committee on Banking Supervision", "year": 2020, "title": "CRE35, IRB approach: treatment of expected losses and provisions (in force from 1 January 2023)",
              "in": "Basel Framework, Bank for International Settlements", "url": "https://www.bis.org/basel_framework/chapter/CRE/35.htm?inforce=20230101&published=20200327", "seen": OPENED},
    "sanchez2026": {"authors": "Sánchez Canales, J.; Hirth, L.", "year": 2026, "title": "De-risking renewable energy investments: Assessing contract design and project finance using operational wind park data",
                    "in": "arXiv preprint 2605.23400, version 1", "url": "https://arxiv.org/abs/2605.23400", "seen": OPENED},
    "may2017": {"authors": "May, N.; Neuhoff, K.", "year": 2017, "title": "Financing Power: Impacts of Energy Policies in Changing Regulatory Environments",
                "in": "DIW Discussion Paper 1684, DIW Berlin. A later version is in The Energy Journal 42(4), 131-152, 2021, 10.5547/01956574.42.4.nmay (record only)",
                "url": "https://www.diw.de/documents/publikationen/73/diw_01.c.565302.de/dp1684.pdf", "seen": OPENED},
    "nist_combination": {"authors": "National Institute of Standards and Technology", "year": None, "title": "Combining uncertainty components",
                         "in": "The NIST Reference on Constants, Units and Uncertainty", "url": "https://physics.nist.gov/cuu/Uncertainty/combination.html", "seen": OPENED},
    "nist_normal": {"authors": "National Institute of Standards and Technology", "year": None, "title": "1.3.6.6.1. Normal Distribution",
                    "in": "NIST Engineering Statistics Handbook", "url": "https://www.itl.nist.gov/div898/handbook/eda/section3/eda3661.htm", "seen": OPENED},
    "sam": {"authors": "National Renewable Energy Laboratory", "year": None, "title": "Debt and Equity", "in": "System Advisor Model (SAM) Help",
            "url": "https://samrepo.nlr.gov/help/mtf_debt_and_equity.html", "seen": OPENED},
    "biws": {"authors": "Breaking Into Wall Street", "year": None, "title": "Debt Sculpting vs Debt Sizing in Project Finance: Full Tutorial", "in": "training site",
             "url": "https://breakingintowallstreet.com/kb/project-finance/debt-sculpting-vs-debt-sizing/", "seen": OPENED},
    "farooquee2015": {"authors": "Farooquee, A. A.; Shrimali, G.", "year": 2015,
                      "title": "Reaching India's Renewable Energy Targets Cost-Effectively: A Foreign Exchange Hedging Facility. Technical Paper", "in": "Climate Policy Initiative",
                      "url": "https://www.climatepolicyinitiative.org/wp-content/uploads/2015/06/Reaching-Indias-Renewable-Energy-Targets-Foreign-Exchange-Hedging-Facility_Technical-Paper.pdf", "seen": OPENED},
    "kim2015": {"authors": "Kim, Y.", "year": 2015, "title": "Slides on Korean policy for photovoltaics (the slides carry no title)", "in": "Asia Clean Energy Forum, Asian Development Bank",
                "url": "https://asiacleanenergyforum.adb.org/wp-content/uploads/2015/06/kim-yeonji-150611_ADB_%EB%B0%9C%ED%91%9C3.pdf", "seen": OPENED},
    "energyact2013": {"authors": "United Kingdom", "year": 2013, "title": "Energy Act 2013, Explanatory Notes, Chapter 2: Contracts for difference", "in": "legislation.gov.uk",
                      "url": "https://www.legislation.gov.uk/ukpga/2013/32/notes/division/2/2/2?view=plain", "seen": OPENED},
    "cfdmetering": {"authors": "Government of the United Kingdom", "year": 2014, "title": "CfD - Metering Policy: Baseload Dual Scheme Facilities and Biomass Conversions", "in": "GOV.UK",
                    "url": "https://assets.publishing.service.gov.uk/government/uploads/system/uploads/attachment_data/file/289356/CfD_Metering_-_Baseload_Duel_Scheme_Facilities_and_BioConversions_finalised.pdf", "seen": OPENED},
    "udel": {"authors": "University of Delaware", "year": None, "title": "Debt and Taxes I, page 2 (lecture notes FINC851)", "in": "University of Delaware",
             "url": "https://www1.udel.edu/Finance/dandeli/FINC851/lectures/l5/l5p2.htm", "seen": OPENED},
    "fabra2013": {"authors": "Fabra, N.; Reguant, M.", "year": 2013, "title": "Pass-through of Emissions Costs in Electricity Markets", "in": "NBER Working Paper 19613",
                  "url": "https://www.nber.org/papers/w19613", "seen": OPENED},
    "euets_free": {"authors": "European Commission", "year": None, "title": "Allocation to industrial installations", "in": "EU Emissions Trading System, Climate Action",
                   "url": "https://climate.ec.europa.eu/areas-action/carbon-markets/eu-emissions-trading-system-eu-ets/free-allocation/allocation-industrial-installations_en", "seen": OPENED},
    "cpfnotice": {"authors": "HM Revenue & Customs", "year": 2023, "title": "Excise Notice CCL1/6: a guide to carbon price floor", "in": "GOV.UK",
                  "url": "https://www.gov.uk/government/publications/excise-notice-ccl16-a-guide-to-carbon-price-floor/excise-notice-ccl16-a-guide-to-carbon-price-floor", "seen": OPENED},
    "homer_crf": {"authors": "HOMER Energy", "year": None, "title": "Capital Recovery Factor", "in": "HOMER Pro 3.16 documentation",
                  "url": "https://homerenergy.com/products/pro/docs/latest/capital_recovery_factor.html", "seen": OPENED},
    "lazar2016": {"authors": "Lazar, J.", "year": 2016, "title": "Electricity Regulation in the US: A Guide. Second Edition", "in": "The Regulatory Assistance Project",
                  "url": "https://www.raponline.org/wp-content/uploads/2023/09/rap-lazar-electricity-regulation-US-june-2016.pdf", "seen": OPENED},
    "steffen2020": {"authors": "Steffen, B.", "year": 2020, "title": "Estimating the cost of capital for renewable energy projects", "in": "Energy Economics 88, 104783",
                    "doi": "10.1016/j.eneco.2020.104783", "seen": RECORD},
    "egli2018": {"authors": "Egli, F.; Steffen, B.; Schmidt, T. S.", "year": 2018, "title": "A dynamic analysis of financing conditions for renewable energy technologies",
                 "in": "Nature Energy 3(12), 1084-1092", "doi": "10.1038/s41560-018-0277-y", "seen": RECORD},
    "yescombe2014": {"authors": "Yescombe, E. R.", "year": 2014, "title": "Financial Structuring", "in": "Principles of Project Finance, 313-343, Elsevier",
                     "doi": "10.1016/b978-0-12-391058-5.00012-6", "seen": RECORD},
    "mm1963": {"authors": "Modigliani, F.; Miller, M. H.", "year": 1963, "title": "Corporate Income Taxes and the Cost of Capital: A Correction",
               "in": "American Economic Review 53(3), 433-443", "url": "https://typeset.io/papers/corporate-income-taxes-and-the-cost-of-capital-a-correction-5bwwtbe3ad", "seen": RECORD},
    "merton1974": {"authors": "Merton, R. C.", "year": 1974, "title": "On the Pricing of Corporate Debt: The Risk Structure of Interest Rates", "in": "The Journal of Finance 29(2), 449-470",
                   "doi": "10.1111/j.1540-6261.1974.tb03058.x", "seen": RECORD},
    "merton1977": {"authors": "Merton, R. C.", "year": 1977, "title": "An analytic derivation of the cost of deposit insurance and loan guarantees",
                   "in": "Journal of Banking & Finance 1(1), 3-11", "doi": "10.1016/0378-4266(77)90015-2", "seen": RECORD},
    "cbo2012": {"authors": "Congressional Budget Office", "year": 2012, "title": "Fair-Value Accounting for Federal Credit Programs", "in": "Congressional Budget Office",
                "url": "https://www.cbo.gov/publication/43027", "seen": RECORD},
}


def _f(name: str, formula: str, says: str, kind: str, symbols: str, *references: tuple[str, str], no_reference: str = "") -> dict[str, Any]:
    return {"name": name, "formula": formula, "says": says, "kind": kind, "symbols": symbols, "references": references, "no_reference": no_reference}


def _read(source: str) -> tuple[str, str]:
    return source, _UNREAD


_SCULPT = "Gives the largest debt service of a period as CFADS / DSCR. It sizes the loan as the present value of CFADS over the loan life coverage ratio, and calls the two ways equal apart from advanced cases."
_EL = "Writes expected loss, as a share of the exposure, as PD * LGD (section 2, page 4)."

FORMULAS: dict[str, dict[str, Any]] = {
    "cfads": _f("Cash flow available for debt service", "CFADS = revenue - operating cost - tax", "What is left each year to pay interest and principal.", DEFINITION,
                "all in currency/MW/yr",
                ("sam", "Takes cash available for debt service as earnings before interest, depreciation, taxes and amortisation, less reserve funding. It leaves tax out; here tax is taken off."),
                ("biws", "Defines CFADS as EBITDA less maintenance investment, change in working capital and cash taxes.")),
    "debt_size": _f("Size of the loan", "D0 = min(share * investment, sum(CFADS / DSCR / (1 + r)^t))", "The loan is the smaller of the largest debt share and what the cash flow can serve at the DSCR.", PRACTICE,
                    "D0 loan (currency/MW), r loan rate (1/yr), t year of the tenor", ("biws", _SCULPT),
                    ("sam", "Says that SAM sizes debt from cash available for debt service, the loan rate and a constant DSCR. The equation is a picture and was not read."), _read("yescombe2014")),
    "needed_price": _f("Needed price", "equity spent = sum((CFADS - debt service) / (1 + r_e)^t) at the price p*", "The price at which equity earns exactly its required return.", DEFINITION,
                       "r_e required return of equity (1/yr), p* needed price (currency/MWh)",
                       ("sanchez2026", "Solves for the support level at which debt service is just covered and expected dividends at the return of equity just pay the equity (equations 13 and 14, section 3.3).")),
    "wacc": _f("WACC as a result", "0 = -investment + sum((CFADS without interest) / (1 + w)^t) at the price p*", "The one discount rate at which the cash flow without loans is worth nothing at the needed price.", DEFINITION,
               "w WACC (1/yr)", _read("steffen2020"),
               no_reference="No text was read that defines it this way. It is used because the debt share changes every year, so no single weighted average gives the needed price back."),
    "wacc_first_year": _f("WACC by the usual formula", "WACC = D/I * r * (1 - tax) + (1 - D/I) * r_e", "The weighted mean of the rates of loan and equity on the first day. For information; it does not give the needed price.", PRACTICE,
                          "D money lent, I investment (currency/MW), r loan rate, r_e return of equity (1/yr)",
                          ("may2017", "Writes the cost of capital as r_debt * d + r_equity * e, without tax (equation 3, page 12)."),
                          ("udel", "Names Modigliani and Miller (1963) for the point that interest lowers tax. Does not state this formula in its text."), _read("mm1963"), _read("steffen2020")),
    "cfads_cv": _f("Volatility of CFADS from price and output", "cv = eta * sqrt((a*cQ)^2 + (b*cP)^2 + 2*rho*a*b*cQ*cP) / CFADS, a = E*(p - v), b = E*(1 - q)*P",
                   "Output moves the margin of all energy; the market price moves only the energy without a contract. Fixed costs lower CFADS but not its spread, so they raise the volatility.", ASSUMPTION,
                   "E energy (MWh/MW/yr), p mean price, P market price, v variable cost (currency/MWh), q contracted share, cQ and cP volatility of output and price, rho their correlation, eta = 1 - tax rate where losses are refunded, else 1",
                   ("nist_combination", "Gives the first-order rule for the variance of a function of several quantities, with their covariance. The use on CFADS is our own."),
                   ("sanchez2026", "Measures risk by standard deviation / mean, but of yearly revenue, not of CFADS (equation 11, section 3.2).")),
    "mixed_cv": _f("Volatility of a part-covered project", "cv^2 = o^2 + ((1-q)*z)^2 + 2*rho*o*(1-q)*z, with u^2 = o^2 + z^2 + 2*rho*o*z",
                   "A contract for the share q takes that share of the price risk away and leaves the risk of output.", ASSUMPTION,
                   "u, o volatility of CFADS without and with a full contract, z the price part, q contracted share, rho correlation of price and output",
                   ("nist_combination", "Gives the first-order rule for the variance of a sum with covariance. The split into output and price is our own."),
                   no_reference="No source was found for the mix. It assumes the same mean CFADS with and without the contract, and a contract that covers a share of what is produced."),
    "shortfall_chance": _f("Chance of a shortfall in a year", "chance = PHI(-(1 - 1/DSCR) / cv)", "The chance that CFADS is below the debt service of the year. It uses the DSCR the project has, not the required one.", ASSUMPTION,
                           "PHI normal distribution function, DSCR expected CFADS / debt service, cv volatility of CFADS", ("nist_normal", "Defines the normal distribution function PHI. Says nothing about CFADS."),
                           no_reference="No source was found for this formula. It follows from taking CFADS as normally distributed, each year by itself. Real cash flows have other tails, and bad years come together."),
    "default_rate": _f("Default rate", "PD = k * mean(chance)", "A year with a shortfall is not yet a default: reserves, sponsors and new terms stand between. k is the stated share of shortfall years that end in default.", ASSUMPTION,
                       "PD default rate (1/yr), k calibration factor stated by the user, mean over the years of the loan",
                       no_reference="No source was found for a value or for a factor of this form. k must be calibrated to observed defaults or spreads by the user, so there is no default value."),
    "spread": _f("Spread from risk", "spread = (1 - phi) * PD * LGD + margin", "The lender asks for its mean loss on what is not guaranteed, and a margin for cost, capital and profit.", ASSUMPTION,
                 "phi guaranteed share, LGD loss share, margin of the lender (1/yr)", ("bcbs2005", _EL + " Says that banks treat it as a cost and cover it by pricing and provisions (page 2)."),
                 ("cre35", "Sets expected loss as PD * LGD for exposures not in default (paragraph 35.3)."), _read("merton1974"),
                 no_reference="No source was read for the step from expected loss to a spread with one constant margin, nor for the factor 1 - phi. Both are simplifications."),
    "stated_spread": _f("Stated spread", "spread = q * contract_spread + (1 - q) * spread", "The stated spreads with and without a contract, by the contracted share.", ASSUMPTION,
                        "q mean contracted share over the tenor", ("may2017", "Says that long contracts and steady revenue lower what lenders ask for (section 4.1). Gives no such mix."),
                        no_reference="No source was found for a linear mix of the two spreads."),
    "market_loan_rate": _f("Rate of the market loan", "r_mkt = base + spread + fee - support", "The project pays base rate, spread and the guarantee fee; interest support is taken off.", PRACTICE,
                           "all in 1/yr; the fee is a rate on all of the domestic market loan, not on its guaranteed part", _read("egli2018"), _read("steffen2020"),
                           no_reference="No text was read that writes the rate this way. Base rate plus margin is how loans are quoted; fee and support are defined here."),
    "foreign_rate": _f("Foreign capital", "r = (1 - h) * r_mkt + h * (foreign rate + hedging cost)", "A share of the market loan comes from abroad at its own rate and the cost of hedging the currency.", PRACTICE,
                       "h foreign share of the market loan, rates in 1/yr", ("farooquee2015", "Adds the yearly cost of hedging to a foreign loan and finds it nearly as dear as a domestic one in India (section 1, page 2). Gives no formula for a mix.")),
    "required_dscr": _f("DSCR from an accepted chance", "DSCR = 1 / (1 + cv * PHI^-1(PD*))", "The DSCR at which the chance of a shortfall is exactly what the bank accepts. No DSCR is enough where 1 + cv * PHI^-1(PD*) is not above 0.", ASSUMPTION,
                        "PD* accepted chance of a shortfall in a year, below 0.5", ("sanchez2026", "Names debt set so that the chance of missing a minimum DSCR stays below a threshold as a possible extension (page 18). Does not do it; its own rule is a DSCR of at least 1 in every year."),
                        no_reference="No source was found for this formula. It is the shortfall formula solved for the DSCR and shares its assumptions."),
    "fixed_point": _f("Terms that agree with each other", "(spread, DSCR) = f(price, debt, tax, interest) of the project with that spread and DSCR", "Repeated from the cheapest loan until nothing moves. It stops with a message where it does not settle.", ASSUMPTION,
                      "", no_reference="This is a way of solving, not a finding. A second point with a dearer loan could exist and is not looked for."),
    "public_connection": _f("Public connection cost", "I = capex + (connection - C_pub) - subsidy", "The part of the connection the public pays is not invested by the project.", DEFINITION, "C_pub in currency/MW",
                            no_reference="It is bookkeeping: who pays an amount."),
    "rec_income": _f("Income from certificates", "P = SMP + weight * REC", "Energy sold in the market earns the market price and the weighted certificate price. One way to treat the RPS; the other is the obligation (certificate_income).", PRACTICE,
                     "SMP market price, REC certificate price (currency/MWh), weight (-)", ("kim2015", "States the revenue of renewable developers under the Korean RPS as REC price * multiplier + SMP (slide 7).")),
    "certificate_income": _f("Income from the obligation (RPS)", "P = SMP + weight * p_c", "Certificates at the price expected from the obligation: the stated one, or the one found in the year before. Energy under a contract earns them only where the user says so.", ASSUMPTION,
                             "p_c certificate price (currency/certificate), weight (certificates/MWh)", no_reference="It takes the last price for all later years and all certificates as sold. Neither is a forecast."),
    "ppa_price": _f("Price of a new PPA", "p = p_low + sigma * (p_high - p_low)", "The seller earns at p_low what its best other way of selling gives; the buyer pays at p_high what it no longer pays its supplier.", ASSUMPTION,
                    "p in currency/MWh; sigma share of the seller (-), from ppa_price_rule", no_reference="Where in the range two parties meet is a choice of the user."),
    "carbon_cost": _f("Carbon price in the variable cost", "v = variable cost + co2 * carbon price", "Each MWh pays for what it emits, at the price of the policy.", DEFINITION,
                      "variable cost in currency/MWh, co2 emissions of the project (t/MWh), carbon price (currency/t)", no_reference="It is bookkeeping: a price times a quantity."),
    "carbon_floor": _f("Carbon price with a floor", "p = max(P, F); with a receiver of the floor: allowance price a = P, charge on top u = max(F - P, 0); without: a = max(P, F), u = 0", "A tonne never costs less than the floor. The user says whether the difference is a charge of its own or the floor holds the allowance price up.", DEFINITION,
                       "P market price, F floor, a, u and p in currency/t, by year",
                       ("cpfnotice", "Describes a floor collected as a charge: the carbon price floor for power plants is made by taxing the fuels they burn (sections 1.1 and 2.1). Gives no formula with a market price."),
                       no_reference="No text was read for the formula itself. It is the meaning of a floor."),
    "carbon_paid": _f("What a plant pays for carbon", "C = p * max(E - N, 0) - sold * a * max(N - E, 0); N = (1 - beta) * (b * Q + A), or (1 - beta) * E where no b and A are stated", "The plant pays for what it emits beyond its free allowances over the year. What is left is sold at the allowance price where a buyer is stated, and lapses otherwise.", DEFINITION,
                      "E emissions (t/yr), Q output (MWh/yr), N free allowances (t/yr), beta share to be bought (-), b benchmark (t/MWh), A yearly amount (t/yr), sold 1 or 0, p and a in currency/t",
                      ("euets_free", "Says that free allocation is worked out from benchmarks for each product and may change when production changes much. Its rule has more factors than this one, and it is about industry."),
                      no_reference="No text was read for the share beta on top of a benchmark. It is bookkeeping with what the user states."),
    "carbon_offer": _f("Carbon in the offered cost", "c = p * r * (beta + s * (1 - beta)); with a benchmark or an amount: c = p * (r - (1 - beta) * b), or -sold * a * ((1 - beta) * b - r) below 0", "A free allowance that could be sold is worth its price, so a full offer counts it (s = 1). A benchmark comes only with output, so it lowers the cost of one more MWh. A yearly amount does not.", ASSUMPTION,
                       "r emissions (t/MWh), s counted share of the value of free allowances (-): 1 full, 0 only what is paid; the rest as above",
                       ("fabra2013", "Finds in its abstract that emissions costs are almost fully passed through to power prices. Only the abstract was read; it does not state this formula."),
                       no_reference="No text was read for a share between full and paid. It is a rule the user states."),
    "present_value": _f("Present value of who pays", "V = sum(x_t / (1 + rho)^t)", "Outlays of others at their own stated discount rate, on the start-up day.", DEFINITION, "rho discount rate of the payer (1/yr)",
                        no_reference="It is the definition of present value. The rate is an input."),
    "policy_loan_cost": _f("Cost of a cheap loan", "C = sum(lent / (1 + rho)^tau) - sum(service / (1 + rho)^t)", "What the lender gives up by lending below its own discount rate. Losses on the policy loan are not in it.", DEFINITION,
                           "lent and service in currency/MW", no_reference="It is the present value of the loan's own payments."),
    "guarantee_cost": _f("Guarantee, mean loss less fee", "C = sum((phi * PD * LGD - fee) * balance / (1 + rho)^t)", "The guarantor bears the mean loss on the guaranteed part and earns the fee on all of the domestic market loan.", PRACTICE,
                         "balance of the domestic market loan at the start of the year (currency/MW)", ("bcbs2005", _EL + " The guarantee itself is not treated there."), _read("merton1977")),
    "guarantee_risk": _f("Guarantee with a price of risk", "C_risk = C + sum(phi * price of risk * balance / (1 + rho)^t)", "Mean loss leaves out that losses come in bad times; the stated price of risk adds what a private guarantor would ask for that.", ASSUMPTION,
                         "price of risk stated by the user (1/yr)", _read("cbo2012"), _read("merton1977"),
                         no_reference="No text was read that supports a constant yearly rate on the guaranteed balance. It keeps the mean loss and the risk apart."),
    "cfd": _f("Contract for difference", "C = sum((P_strike - SMP) * Q / (1 + rho)^t)", "The buyer pays the difference to the strike price, and receives it when the market price is above.", DEFINITION,
              "Q energy under the contract (MWh/MW/yr)", ("cfdmetering", "Says that generators receive or pay the product of metered output and the difference between strike and reference price (page 2)."),
              ("energyact2013", "Describes payments in both directions between strike and reference price (paragraphs 12 and 13).")),
    "avoided_rec": _f("Avoided certificates", "avoided = -sum(weight * REC * Q_market / (1 + rho)^t) of the comparison policy", "Certificates paid under the comparison policy are saved when another policy takes its place.", ASSUMPTION,
                      "Q_market energy without a contract (MWh/MW/yr)", no_reference="It is our bookkeeping. It assumes that the certificates of the project would have been bought at the stated price and are not replaced by others."),
    "supply_tariff": _f("Tariff that follows cost", "a' = a + f * (share * T * w / sum(w * MWh) - s - a), k' = k + f * ((1 - share) * T * w / sum(w * MW) - k)",
                        "The tariff of the next year takes a stated share of the step to what would have covered the cost of this year. A limit cuts both parts alike.", ASSUMPTION,
                        "a added to the stated price and s its mean (currency/MWh), k price of the highest MW in the year (currency/MW/yr), f share of the gap that is closed, T what is to be covered (currency), w weight of the group",
                        ("lazar2016", "Divides the revenue requirement by sales to get rates (Figure 12-1), and calls the time between a change of cost and a change of rates regulatory lag (12.1.3). Its demand charge goes by the highest metered use of a billing period (Glossary)."),
                        no_reference="The stated share of the gap, and one year as the lag, are choices of this model."),
    "tariff_deficit": _f("Deficit of the seller", "D = (1 + mu) * (sum(paid - received) + G) + E - R, E' = sum(D of the last n years / n)",
                         "What the income under tariffs misses. It stays with the seller as less cash or more debt, and comes back over n years where the user says so.", DEFINITION,
                         "mu margin, G yearly cost of the grid less the charges its owner got, E what is due of earlier deficits, R income under tariffs (all currency)", no_reference="It is bookkeeping: cost less income."),
    "refund": _f("Refund", "x = (F + H) * b / sum(b), F = min(W, what is left of the incomes)",
                 "The incomes are divided by customers, sites, MWh or bills. Per MWh, and by the bill of the same year, it lowers the price of a further MWh; else it is a lump sum.", DEFINITION,
                 "W share of the incomes or the stated amount, H what the payer of the rest adds (currency), b customers, sites, MWh or bill of a site", no_reference="It is a division of a stated sum."),
    "grid_recovery": _f("Yearly cost of a line", "A = (V_own + sum(V_i * crf(r_i, T_i) * a(rho, T_i))) / a(rho, L)",
                        "The equal amount each year of the life that serves the loans and earns the owner's money its rate. A grant is not in it, and a cheap loan makes it smaller.", ASSUMPTION,
                        "V money of a source on the first day of operation, with interest while it is built (currency), r and T rate and term of a loan, rho rate of the owner's money (1/yr), "
                        "L life (years), a(rho, T) = sum((1 + rho)^-t), crf = 1 / a",
                        ("homer_crf", "States that the factor turns a present value into equal yearly payments, and that 1000 at 7 % over 5 years is paid back with 243.90 a year. Its equation is a picture and was not read."),
                        ("lazar2016", "Gives a utility's yearly need as rate base times rate of return plus operating expenses (Figure 8-1). There the need falls as the investment is written off; here it is level."),
                        no_reference="Joining sources of different rates and terms into one level amount is worked out here, not taken from a text."),
    "line_widening": _f("Lines of a year in which the actors decide", "min sum(A * e) + sum_t(w * (sum(c * q) + V * u)), e >= plan, e <= most MW left",
                        "With line_rule = optimise: the wider lines and the dispatch of the year in which they come online that together cost least. Plants, what is being built, the decisions of the year and "
                        "demand are given.", ASSUMPTION,
                        "e MW begun this year, A yearly cost of a line (currency/MW/yr), w hours, c running cost and V value of load not served (currency/MWh), q output and u load not served (MW)",
                        no_reference="It is the problem of the optimisation baselines of this model with the lines as the only decisions."),
    "debt_limit": _f("Debt limit", "debt + balance + drawn later + max(0, still to pay - loans to come - cash) <= limit",
                     "The same for every actor and for plants and lines. What would exceed it is not begun and is due again the next year.", DEFINITION,
                     "debt the debt account, balance and drawn later of its loans, still to pay for what it is building less grants (all currency)", no_reference="It is a sum of what is owed."),
}


def registry(ids: list[str] | None = None) -> dict[str, Any]:
    """The named formulas, or all, each with its references written out.

    Raises:
        ValueError: a name is not known.
    """
    unknown = [i for i in ids or [] if i not in FORMULAS]
    if unknown:
        raise ValueError(f"no formula named {', '.join(unknown)}; there are {', '.join(FORMULAS)}")
    return {
        "kinds": {DEFINITION: "true by definition", PRACTICE: "how it is usually done", ASSUMPTION: "a simplification of this model"},
        "seen": {OPENED: "the text was read", RECORD: "only the bibliographic record was confirmed; nothing is claimed about the content"},
        "formulas": [{"id": i, **FORMULAS[i], "references": [{**_link(SOURCES[s]), "supports": what} for s, what in FORMULAS[i]["references"]]} for i in ids or FORMULAS],
    }


def _link(source: dict[str, Any]) -> dict[str, Any]:
    return {**source, "doi": source.get("doi"), "url": source.get("url") or f"https://doi.org/{source['doi']}"}


def used_by(s: Setup, from_risk: bool) -> list[str]:
    """The formulas behind the finance of one project, in the order of the steps from risk to who pays."""
    risk, loan = s.risk, bool(s.terms.loans)
    chosen = {
        "cfads": True, "public_connection": s.public_connection > 0, "rec_income": s.rec > 0, "certificate_income": any(s.certificates), "carbon_cost": s.carbon_price > 0,
        "carbon_floor": any(c.floor is not None for c in s.terms.carbon), "carbon_paid": bool(s.terms.carbon), "carbon_offer": bool(s.terms.carbon),
        "cfads_cv": from_risk and risk is not None and risk.stated_cv is None, "mixed_cv": from_risk and risk is not None and risk.stated_cv is not None and any(s.sale.covered),
        "shortfall_chance": from_risk, "default_rate": from_risk, "spread": from_risk, "stated_spread": loan and not from_risk and any(s.sale.covered),
        "market_loan_rate": loan, "foreign_rate": loan and s.foreign_share > 0, "required_dscr": from_risk and risk is not None and risk.accepted is not None,
        "debt_size": loan, "fixed_point": from_risk, "needed_price": True, "wacc": True, "wacc_first_year": True, "present_value": s.payer_rate is not None,
        "policy_loan_cost": s.payer_rate is not None and any(x.name == "policy" for x in s.terms.loans),
        "guarantee_cost": loan and (s.guaranteed > 0 or s.fee > 0), "guarantee_risk": loan and s.guaranteed > 0,
        "ppa_price": any(s.sale.ppa), "cfd": s.payer_rate is not None and any(s.sale.cfd), "avoided_rec": s.payer_rate is not None and s.rec > 0,
    }
    return [name for name, used in chosen.items() if used]
