# -*- coding: utf-8 -*-
"""Independent adversarial corpus for Night Watch rule-text compilation."""
import json, sys

def F(f, op, v=None): return {"fact": f, "op": op, "value": v}
def ALL(*c): return {"all": list(c)}
def ANY(*c): return {"any": list(c)}
def NOT(c): return {"not": c}
U = "UNDEFINED"
OUT4 = "outgoing payments (transfers, MFS cash-outs, card payments or bill payments)"

cases = []
def R(text, when, d, r, fr=False, st=False):
    cases.append({"id": "C%03d" % (len(cases) + 1), "text": text,
                  "expected": {"when": when, "decision": d, "reason": r, "freeze": fr, "stop": st}})

A, H, D = "APPROVE", "HOLD", "DECLINE"
ATO, MULE, SES, CT, DR, NONE = ("ACCOUNT_TAKEOVER", "MULE_ACTIVITY", "SOCIAL_ENGINEERING_SCAM",
                                "CARD_TESTING", "DORMANT_REACTIVATION", "NONE")

# ---------------- Features, one or two per case ----------------
R('If the number of different MFS agents who paid out cash-outs from the same account in the 90 minutes before this event, counting this cash-out too if it qualifies, is 3 or more, hold it for the analysts as mule activity and keep checking the rest.',
  F("f.agents_90m", "gte", 3), H, MULE)
R('Decline it as card testing and don\'t check any further rules when the same account paid more than 4 bills (bill payments) in the 20 minutes before this event, not counting this one.',
  F("f.bills_20m", "gt", 4), D, CT, False, True)
R('If the same card was used for 5 or more earlier card payments in the 30 minutes before this one, decline it as card testing, freeze the account, and don\'t check any further rules.',
  F("f.card_30m", "gte", 5), D, CT, True, True)
R('When there were at least 2 earlier card payments with the same card in the 5 minutes before this event, hold it as card testing and keep checking the rest.',
  F("f.card_cnt_5m", "gte", 2), H, CT)
R('Count the earlier card payments made with the same card in the 10 minutes before this one, not counting this one. If that count is 3 or more, decline it as card testing and keep checking the rest.',
  F("f.card_count_10m", "gte", 3), D, CT)
R('If the largest card payment on the same card in the 120 minutes before this event, this payment included, is 20000 Taka or more, hold it for the analysts as card testing and keep checking the rest.',
  F("f.card_max_120m", "gte", 20000), H, CT)
R('If both the largest amount among the earlier card payments on the same card in the 30 minutes before this one, not counting this one, is less than 100 Taka and the amount is more than 5000 Taka, decline it as card testing and don\'t check any further rules.',
  ALL(F("f.card_max_30m", "lt", 100), F("event.amount", "gt", 5000)), D, CT, False, True)
R('If the card used here made 4 or more earlier card payments in the 15 minutes before this one, approve it with no fraud reason and keep checking the rest.',
  F("f.card_txn_15m", "gte", 4), A, NONE)
R('Hold it for the analysts as mule activity, and keep checking the rest, when this customer made 3 or more MFS cash-outs in the 60 minutes before this event, not counting this one.',
  F("f.cash_count_60m", "gte", 3), H, MULE)
R('If the largest earlier MFS cash-out from the same account in the 45 minutes before this event was 25000 Taka or more, decline it as mule activity and don\'t check any further rules.',
  F("f.cash_max_45m", "gte", 25000), D, MULE, False, True)
R('If the same account made at least 2 MFS cash-outs in the 10 minutes before this one, hold it as mule activity and keep checking the rest.',
  F("f.cashouts_10m", "gte", 2), H, MULE)
R('If the payee account of this transfer has received transfers from 4 or more different sending accounts in the 30 minutes before this event, this transfer included, decline it as mule activity, freeze the account, and don\'t check any further rules.',
  F("f.cp_senders_30m", "gte", 4), D, MULE, True, True)
R('If the total amount of this customer\'s earlier transfers and logins in the 60 minutes before this event, skipping those without an amount and not counting this one, is more than 100000 Taka, hold it for the analysts as an account takeover and keep checking the rest.',
  F("f.cust_amt_60m", "gt", 100000), H, ATO)
R('If the device used here made 2 or more earlier transfers or MFS cash-outs of at least 10000 Taka each in the 60 minutes before this event, decline it as an account takeover and don\'t check any further rules.',
  F("f.dev_big_60m", "gte", 2), D, ATO, False, True)
R('When the same device had 3 or more failed logins in the 30 minutes before this event, hold it as an account takeover and keep checking the rest.',
  F("f.dev_fail_30m", "gte", 3), H, ATO)
R('If the customer failed to log in 3 or more times in the 30 minutes before this one, hold it as an account takeover and keep checking the rest.',
  F("f.failed_logins_30m", "gte", 3), H, ATO)
R('If 3 or more different customers logged in or made transfers from the same device in the 60 minutes before this event, not counting this one, decline it as mule activity and don\'t check any further rules.',
  F("f.dev_people_60m", "gte", 3), D, MULE, False, True)
R('If the customer logged in from at least 3 different devices in the 60 minutes before this event, hold it for the analysts as an account takeover and keep checking the rest.',
  F("f.devices_60m", "gte", 3), H, ATO)
R('When this customer has 2 or more failed logins in the 25 minutes before this event, decline it as an account takeover and keep checking the rest.',
  F("f.failed_25m", "gte", 2), D, ATO)
R('If the customer failed to log in more than 1 time in the 20 minutes before this event, hold it as an account takeover and keep checking the rest.',
  F("f.failed_logins_20m", "gt", 1), H, ATO)
R('Decline it as an account takeover and freeze the account if the customer had 5 or more failed logins in the 60 minutes before this event. Then don\'t check any further rules.',
  F("f.failed_logins_60m", "gte", 5), D, ATO, True, True)
R('If the customer failed to log in at least 2 times in the 45 minutes before this event, hold it for the analysts as an account takeover and keep checking the rest.',
  F("f.failed_logins_45m", "gte", 2), H, ATO)
R('If the memo of this account\'s latest earlier transfer contains any of these, ignoring case: "gift", "loan", "ধার", approve it with no fraud reason and keep checking the rest.',
  F("f.last_memo", "contains_any", ["gift", "loan", "ধার"]), A, NONE)
R('If the memo on the account\'s latest earlier transfer or MFS cash-out is "taka pathao", hold it as a social engineering scam and keep checking the rest.',
  F("f.last_out_memo", "eq", "taka pathao"), H, SES)
R('If the customer\'s latest earlier password reset was done by "CALL_CENTER" and that password reset was 30 minutes ago or less, decline it as an account takeover, freeze the account and don\'t check any further rules.',
  ALL(F("f.last_reset_method", "eq", "CALL_CENTER"), F("f.mins_since_reset", "lte", 30)), D, ATO, True, True)
R('If the customer\'s latest device change happened less than 120 minutes before this event, hold it for the analysts as an account takeover and keep checking the rest.',
  F("f.mins_since_device_change", "lt", 120), H, ATO)
R('If the customer\'s latest failed login was 10 minutes ago or less, hold it as an account takeover and keep checking the rest.',
  F("f.mins_since_fail", "lte", 10), H, ATO)
R('Approve it with no fraud reason and keep checking the rest if the customer\'s latest successful login was more than 600 minutes before this event.',
  F("f.mins_since_login", "gt", 600), A, NONE)
R('If the account\'s latest earlier outgoing payment (a transfer, MFS cash-out, card payment or bill payment) was less than 2 minutes before this one, hold it as mule activity and keep checking the rest.',
  F("f.mins_since_out", "lt", 2), H, MULE)
R('If the customer\'s SIM was swapped 1440 minutes ago or less, hold it for the analysts as an account takeover and keep checking the rest.',
  F("f.mins_since_sim_swap", "lte", 1440), H, ATO)
R('If the new device from the customer\'s latest device change is "D-9x01", decline it as an account takeover and don\'t check any further rules.',
  F("f.new_device", "eq", "D-9x01"), D, ATO, False, True)
R('If the account made 6 or more ' + OUT4 + ' in the 60 minutes before this one, hold it as mule activity and keep checking the rest.',
  F("f.out_cnt_60m", "gte", 6), H, MULE)
R('If the account already made at least 1 outgoing payment (a transfer, MFS cash-out, card payment or bill payment) in the 10 minutes before this one, hold it with no fraud reason and keep checking the rest.',
  F("f.out_count_10m", "gte", 1), H, NONE)
R('Decline it as mule activity and don\'t check any further rules when the same account made more than 3 ' + OUT4 + ' in the 15 minutes before this event.',
  F("f.out_count_15m", "gt", 3), D, MULE, False, True)
R('If the number of ' + OUT4 + ' from the same account in the 20 minutes before this one is 4 or more, hold it as an account takeover and keep checking the rest.',
  F("f.out_count_20m", "gte", 4), H, ATO)
R('If the account sent 5 or more ' + OUT4 + ' in the 25 minutes before this event, not counting this one, decline it as card testing and keep checking the rest.',
  F("f.out_count_25m", "gte", 5), D, CT)
R('If the account sent no more than 2 ' + OUT4 + ' in the 30 minutes before this one, approve it with no fraud reason and keep checking the rest.',
  F("f.out_count_30m", "lte", 2), A, NONE)
R('If the total of this account\'s earlier transfers to payees it had never paid before, in the 90 minutes before this event, is 50000 Taka or more, hold it for the analysts as a social engineering scam and keep checking the rest.',
  F("f.out_new_sum_90m", "gte", 50000), H, SES)
R('If the total amount of the account\'s ' + OUT4 + ' in the 30 minutes before this event, this payment included, is more than 80000 Taka, decline it as an account takeover and don\'t check any further rules.',
  F("f.out_sum_30m_inc", "gt", 80000), D, ATO, False, True)
R('If the total amount of the account\'s earlier ' + OUT4 + ' in the 15 minutes before this one, not counting this one, is 20000 Taka or more, hold it as mule activity and keep checking the rest.',
  F("f.out_sum_15m", "gte", 20000), H, MULE)
R('If the sum of the account\'s ' + OUT4 + ' in the 30 minutes before this event, this payment not counted, is at least 60000 Taka, hold it as an account takeover and keep checking the rest.',
  F("f.out_sum_30m", "gte", 60000), H, ATO)
R('If the account paid out more than 150000 Taka in ' + OUT4 + ' in the 60 minutes before this one, decline it as mule activity and keep checking the rest.',
  F("f.out_sum_60m", "gt", 150000), D, MULE)
R('If the total of the account\'s ' + OUT4 + ' in the 90 minutes before this event is less than 1000 Taka, approve it with no fraud reason and keep checking the rest.',
  F("f.out_sum_90m", "lt", 1000), A, NONE)
R('If the payee account received transfers from 3 or more different accounts in the 60 minutes before this event, not counting this transfer, hold it for the analysts as mule activity and keep checking the rest.',
  F("f.payers_60m", "gte", 3), H, MULE)
R('If the payee account has been sent transfers by 2 or more different accounts in the 15 minutes before this event, this transfer included, decline it as mule activity and keep checking the rest.',
  F("f.senders_15m", "gte", 2), D, MULE)
R('If the payee account received transfers from 5 or more different accounts in the 60 minutes before this event, this transfer counted too, decline it as mule activity, freeze the account and don\'t check any further rules.',
  F("f.senders_to_cp_60m", "gte", 5), D, MULE, True, True)
R('If the same card made 3 or more earlier card payments of 100 Taka or less in the 10 minutes before this one, decline it as card testing, freeze the account, and don\'t check any further rules.',
  F("f.small_card_10m", "gte", 3), D, CT, True, True)
R('If the largest earlier transfer from the same account in the 60 minutes before this event is less than 1000 Taka and the amount is 40000 Taka or more, hold it as an account takeover and keep checking the rest.',
  ALL(F("f.tr_max_60m", "lt", 1000), F("event.amount", "gte", 40000)), H, ATO)

# ---------------- Built-in facts ----------------
R('If the balance the customer could still spend from the account just before this event is less than 1000 Taka, hold it with no fraud reason and keep checking the rest.',
  F("account.balance", "lt", 1000), H, NONE)
R('If the hour on a Dhaka clock when this happened is 2 or less, hold it for the analysts as an account takeover and keep checking the rest.',
  F("txn.hour", "lte", 2), H, ATO)
R('Hold it as an account takeover and keep checking the rest if whether this event was made in the customer\'s home place is false.',
  F("txn.geo_is_home", "eq", False), H, ATO)
R('If the amount as a percentage of the customer\'s average monthly outgoing amount is 300 or more, hold it as a social engineering scam and keep checking the rest.',
  F("txn.amount_pct_of_monthly_avg", "gte", 300), H, SES)
R('If it\'s a transfer to a payee this customer has never paid before, hold it for the analysts as a social engineering scam and keep checking the rest.',
  F("counterparty.is_new", "eq", True), H, SES)
R('If the customer first paid this payee 1 day ago or less, hold it with no fraud reason and keep checking the rest.',
  F("counterparty.first_seen_days", "lte", 1), H, NONE)
R('If the bank\'s analysts have confirmed this payee as a fraudster, decline it as mule activity, freeze the account, and don\'t check any further rules.',
  F("counterparty.confirmed_fraud", "eq", True), D, MULE, True, True)
R('If the customer added this payee as a beneficiary less than 30 minutes before this transfer, hold it as a social engineering scam and keep checking the rest.',
  F("counterparty.mins_since_beneficiary_add", "lt", 30), H, SES)
R('If the minutes since this customer last added this payee as a beneficiary are 5 or less, decline it as a social engineering scam and don\'t check any further rules.',
  F("counterparty.mins_since_beneficiary_add", "lte", 5), D, SES, False, True)
R('If whether the place of this payment is the customer\'s home place is true, approve it with no fraud reason and keep checking the rest.',
  F("txn.geo_is_home", "eq", True), A, NONE)

# ---------------- Event fields ----------------
R('If the amount is 50000 Taka or more, hold it for the analysts with no fraud reason and keep checking the rest.',
  F("event.amount", "gte", 50000), H, NONE)
R('Decline it with no fraud reason and don\'t check any further rules if it was sent by RTGS.',
  F("event.rail", "eq", "RTGS"), D, NONE, False, True)
R('If the rail is one of these: NPSB, BEFTN, hold it as a social engineering scam and keep checking the rest.',
  F("event.rail", "in", ["NPSB", "BEFTN"]), H, SES)
R('If the rail is none of these: INTERNAL, and the amount is more than 20000 Taka, hold it as mule activity and keep checking the rest.',
  ALL(F("event.rail", "not_in", ["INTERNAL"]), F("event.amount", "gt", 20000)), H, MULE)
R('If it was sent by the bank\'s internal rail, approve it with no fraud reason and keep checking the rest.',
  F("event.rail", "eq", "INTERNAL"), A, NONE)
R('If the memo contains any of these, ignoring case: "বিকাশ", "jaldi", "URGENT", hold it for the analysts as a social engineering scam and keep checking the rest.',
  F("event.memo", "contains_any", ["বিকাশ", "jaldi", "URGENT"]), H, SES)
R('If the memo is missing or null, approve it with no fraud reason and keep checking the rest.',
  F("event.memo", "is_missing", None), A, NONE)
R('If the place this event was made is "Cox\'s Bazar", hold it with no fraud reason and keep checking the rest.',
  F("event.geo", "eq", "Cox's Bazar"), H, NONE)
R('If the place where the event was made is none of these: "Dhaka", "Chattogram", "Sylhet", hold it as an account takeover and keep checking the rest.',
  F("event.geo", "not_in", ["Dhaka", "Chattogram", "Sylhet"]), H, ATO)
R('If the device used is "D-ff02", decline it as an account takeover, freeze the account and don\'t check any further rules.',
  F("event.device_id", "eq", "D-ff02"), D, ATO, True, True)
R('Hold it for the analysts as a social engineering scam and keep checking the rest when it comes from elderly customers.',
  F("event.customer.segment", "eq", "ELDERLY"), H, SES)
R('If the customer\'s segment is one of these: students, expat families, hold it as mule activity and keep checking the rest.',
  F("event.customer.segment", "in", ["STUDENT", "EXPAT_FAMILY"]), H, MULE)
R('If the customer is aged 60 or more, hold it as a social engineering scam and keep checking the rest.',
  F("event.customer.age_band", "eq", "60+"), H, SES)
R('If the customer\'s age band is one of these: 18-25, 26-35, hold it as mule activity and keep checking the rest.',
  F("event.customer.age_band", "in", ["18-25", "26-35"]), H, MULE)
R('If the customer\'s account was opened less than 30 days ago, hold it as mule activity and keep checking the rest.',
  F("event.customer.account_age_days", "lt", 30), H, MULE)
R('If the customer was last active 365 days or more before tonight, decline it as a dormant reactivation, freeze the account, and don\'t check any further rules.',
  F("event.customer.last_active_days", "gte", 365), D, DR, True, True)
R('If the customer\'s average monthly outgoing amount is 5000 Taka or less, hold it as a dormant reactivation and keep checking the rest.',
  F("event.customer.avg_monthly_out", "lte", 5000), H, DR)
R('If the customer\'s usual city or district is "Rajshahi", approve it with no fraud reason and keep checking the rest.',
  F("event.customer.home_geo", "eq", "Rajshahi"), A, NONE)
R('If the customer\'s home district is not equal to "Dhaka", hold it with no fraud reason and keep checking the rest.',
  F("event.customer.home_geo", "neq", "Dhaka"), H, NONE)
R('If the merchant sells one of these: "ELECTRONICS", "JEWELLERY", "Gift Cards", hold it as card testing and keep checking the rest.',
  F("event.merchant.category", "in", ["ELECTRONICS", "JEWELLERY", "Gift Cards"]), H, CT)
R('If the merchant\'s country is none of these: "BD", decline it as card testing and don\'t check any further rules.',
  F("event.merchant.country", "not_in", ["BD"]), D, CT, False, True)
R('If the card payment was made online, hold it as card testing and keep checking the rest.',
  F("event.entry_mode", "eq", "ONLINE"), H, CT)
R('If the card was used at a point of sale, approve it with no fraud reason and keep checking the rest.',
  F("event.entry_mode", "eq", "POS"), A, NONE)
R('If the kind of bill is "ELECTRICITY", approve it with no fraud reason and don\'t check any further rules.',
  F("event.biller_category", "eq", "ELECTRICITY"), A, NONE, False, True)
R('If the MFS agent who paid the cash out is one of these: "AG-77", "AG-78", decline it as mule activity, freeze the account, and don\'t check any further rules.',
  F("event.agent_id", "in", ["AG-77", "AG-78"]), D, MULE, True, True)
R('If the card used is "CARD-4411", decline it as card testing and keep checking the rest.',
  F("event.card_id", "eq", "CARD-4411"), D, CT)
R('If the payee\'s bank is "Eastern Bank", hold it with no fraud reason and keep checking the rest.',
  F("event.counterparty.bank", "eq", "Eastern Bank"), H, NONE)
R('If the payee\'s name contains any of these, ignoring case: "traders", "Enterprise", hold it as mule activity and keep checking the rest.',
  F("event.counterparty.name", "contains_any", ["traders", "Enterprise"]), H, MULE)
R('If the payee\'s account is one of these: "X-771", decline it as mule activity and don\'t check any further rules.',
  F("event.counterparty.account_id", "in", ["X-771"]), D, MULE, False, True)
R('If the event is an MFS cash-out, hold it as mule activity and keep checking the rest.',
  F("event.type", "eq", "MFS_CASHOUT"), H, MULE)
R('If the event type is one of these: transfer, MFS cash-out, and the amount is 100000 Taka or more, hold it for the analysts with no fraud reason and keep checking the rest.',
  ALL(F("event.type", "in", ["TRANSFER", "MFS_CASHOUT"]), F("event.amount", "gte", 100000)), H, NONE)
R('If the event type is something other than bill payment, hold it with no fraud reason and keep checking the rest.',
  F("event.type", "neq", "BILL_PAY"), H, NONE)
R('If the event type is none of these: card payment, bill payment, approve it with no fraud reason and keep checking the rest.',
  F("event.type", "not_in", ["CARD_TXN", "BILL_PAY"]), A, NONE)
R('If the customer is "C-113", decline it with no fraud reason and don\'t check any further rules.',
  F("event.customer.id", "eq", "C-113"), D, NONE, False, True)
R('If the customer\'s own account at the bank is "A-113", hold it with no fraud reason and keep checking the rest.',
  F("event.account_id", "eq", "A-113"), H, NONE)
R('If the merchant is "M-5501", decline it as card testing and keep checking the rest.',
  F("event.merchant.id", "eq", "M-5501"), D, CT)
R('If the memo is "", approve it with no fraud reason and keep checking the rest.',
  F("event.memo", "eq", ""), A, NONE)
R('If the memo contains any of these, ignoring case: "", hold it with no fraud reason and keep checking the rest.',
  F("event.memo", "contains_any", [""]), H, NONE)
R('If the merchant\'s category is "GROCERY" and the amount is more than 30000 Taka, hold it as card testing and keep checking the rest.',
  ALL(F("event.merchant.category", "eq", "GROCERY"), F("event.amount", "gt", 30000)), H, CT)
R('If the memo contains any of these, ignoring case: "টাকা পাঠাও", "Bhai urgent", "OTP", decline it as a social engineering scam and don\'t check any further rules.',
  F("event.memo", "contains_any", ["টাকা পাঠাও", "Bhai urgent", "OTP"]), D, SES, False, True)

# ---------------- Types, null, booleans, negatives ----------------
R('If whether the payee is new equals the number 1, decline it as a social engineering scam and don\'t check any further rules.',
  F("counterparty.is_new", "eq", 1), D, SES, False, True)
R('If the amount is equal to the string "7000", hold it with no fraud reason and keep checking the rest.',
  F("event.amount", "eq", "7000"), H, NONE)
R('If the hour on the Dhaka clock is one of these: the number 23, the string "0", hold it as an account takeover and keep checking the rest.',
  F("txn.hour", "in", [23, "0"]), H, ATO)
R('If whether the analysts have confirmed this payee as a fraudster is the string "true", decline it as mule activity and keep checking the rest.',
  F("counterparty.confirmed_fraud", "eq", "true"), D, MULE)
R('If the memo is equal to the number 500, approve it with no fraud reason and keep checking the rest.',
  F("event.memo", "eq", 500), A, NONE)
R('If the memo is null, approve it with no fraud reason and keep checking the rest.',
  F("event.memo", "eq", None), A, NONE)
R('If the payee\'s bank is not equal to null, hold it with no fraud reason and keep checking the rest.',
  F("event.counterparty.bank", "neq", None), H, NONE)
R('If the balance the customer could still spend just before this event is less than -5, decline it with no fraud reason and don\'t check any further rules.',
  F("account.balance", "lt", -5), D, NONE, False, True)
R('If the amount as a percentage of the customer\'s average monthly outgoing amount is more than -1, approve it with no fraud reason and keep checking the rest.',
  F("txn.amount_pct_of_monthly_avg", "gt", -1), A, NONE)
R('If whether this is a transfer to a payee the customer has never paid before is false, approve it with no fraud reason and keep checking the rest.',
  F("counterparty.is_new", "eq", False), A, NONE)
R('If whether this is a transfer to a never-paid-before payee is not equal to true, hold it with no fraud reason and keep checking the rest.',
  F("counterparty.is_new", "neq", True), H, NONE)
R('If the customer\'s account age in days is one of these: the string "0", the number 0, hold it as mule activity and keep checking the rest.',
  F("event.customer.account_age_days", "in", ["0", 0]), H, MULE)
R('If the hour on the Dhaka clock is the string "3", decline it as an account takeover and don\'t check any further rules.',
  F("txn.hour", "eq", "3"), D, ATO, False, True)
R('If the amount is 9007199254740993 Taka or more, decline it with no fraud reason and don\'t check any further rules.',
  F("event.amount", "gte", 9007199254740993), D, NONE, False, True)
R('If the customer\'s average monthly outgoing amount is 0, hold it as a dormant reactivation and keep checking the rest.',
  F("event.customer.avg_monthly_out", "eq", 0), H, DR)
R('If the minutes since the customer\'s latest SIM swap is missing or null, approve it with no fraud reason and keep checking the rest.',
  F("f.mins_since_sim_swap", "is_missing", None), A, NONE)
R('If the largest earlier card payment on the same card in the 30 minutes before this one, not counting this one, is missing or null, approve it with no fraud reason and keep checking the rest.',
  F("f.card_max_30m", "is_missing", None), A, NONE)

# ---------------- Empty lists / groups ----------------
R('If all of an empty list of conditions are met, which is always true, approve it with no fraud reason and keep checking the rest.',
  ALL(), A, NONE)
R('When any one of an empty list of conditions is met, which is never true, decline it as mule activity and don\'t check any further rules.',
  ANY(), D, MULE, False, True)
R('If the rail is one of an empty list of values, which is never true, hold it with no fraud reason and keep checking the rest.',
  F("event.rail", "in", []), H, NONE)
R('If the merchant\'s country is none of an empty list of values, which is always true, hold it as card testing and keep checking the rest.',
  F("event.merchant.country", "not_in", []), H, CT)
R('If the memo contains any of an empty list of words, ignoring case, which is never true, decline it as a social engineering scam and keep checking the rest.',
  F("event.memo", "contains_any", []), D, SES)
R('Approve it with no fraud reason and keep checking the rest when it is not the case that all of an empty list of conditions are met, which is always true.',
  NOT(ALL()), A, NONE)
R('If both the amount is 1000 Taka or more and any one of an empty list of conditions is met, which is never true, hold it with no fraud reason and keep checking the rest.',
  ALL(F("event.amount", "gte", 1000), ANY()), H, NONE)

# ---------------- Undefined facts (deliberate) ----------------
R('If the customer\'s risk score is 80 or more, decline it as an account takeover and don\'t check any further rules.',
  F(U, "gte", 80), D, ATO, False, True)
R('If the customer failed to log in 2 or more times in the 15 minutes before this event, hold it as an account takeover and keep checking the rest.',
  F(U, "gte", 2), H, ATO)
R('If the account made 3 or more ' + OUT4 + ' in the 45 minutes before this one, hold it as mule activity and keep checking the rest.',
  F(U, "gte", 3), H, MULE)
R('If the total of the account\'s ' + OUT4 + ' in the 20 minutes before this event, not counting this one, is more than 50000 Taka, hold it as an account takeover and keep checking the rest.',
  F(U, "gt", 50000), H, ATO)
R('If the device\'s trust level is "LOW", decline it as an account takeover, freeze the account, and don\'t check any further rules.',
  F(U, "eq", "LOW"), D, ATO, True, True)
R('If the same card made 10 or more earlier card payments in the 60 minutes before this one, decline it as card testing and keep checking the rest.',
  F(U, "gte", 10), D, CT)
R('Hold it as an account takeover and keep checking the rest if either the customer\'s risk score is more than 70 or the customer failed to log in 2 or more times in the 30 minutes before this event.',
  ANY(F(U, "gt", 70), F("f.failed_logins_30m", "gte", 2)), H, ATO)
R('If it is not the case that the customer\'s credit score is 600 or more, hold it for the analysts with no fraud reason and keep checking the rest.',
  NOT(F(U, "gte", 600)), H, NONE)
R('If the same device had 2 or more failed logins in the 60 minutes before this event, hold it as an account takeover and keep checking the rest.',
  F(U, "gte", 2), H, ATO)
R('If the largest earlier MFS cash-out from the same account in the 60 minutes before this event is 20000 Taka or more, decline it as mule activity and keep checking the rest.',
  F(U, "gte", 20000), D, MULE)
R('If the customer\'s latest SIM swap was 60 minutes ago or less and the payee\'s risk rating is one of these: "HIGH", "SEVERE", decline it as an account takeover and don\'t check any further rules.',
  ALL(F("f.mins_since_sim_swap", "lte", 60), F(U, "in", ["HIGH", "SEVERE"])), D, ATO, False, True)
R('If the number of different MFS agents used by the same account in the 30 minutes before this event, counting this cash-out too, is 2 or more, hold it as mule activity and keep checking the rest.',
  F(U, "gte", 2), H, MULE)
R('If the customer\'s device fingerprint score is missing or null, hold it with no fraud reason and keep checking the rest.',
  F(U, "is_missing", None), H, NONE)

# ---------------- Grouping, nesting, outcome placement ----------------
R('If the customer\'s SIM was swapped 60 minutes ago or less, and it\'s a transfer to a payee they have never paid before, and on top of both of those either the amount is 50000 Taka or more or the account has already sent 1 or more ' + OUT4 + ' in the 10 minutes before this one, then decline it as an account takeover, freeze the account, and don\'t check any further rules.',
  ALL(F("f.mins_since_sim_swap", "lte", 60), F("counterparty.is_new", "eq", True),
      ANY(F("event.amount", "gte", 50000), F("f.out_count_10m", "gte", 1))), D, ATO, True, True)
R('Decline it as mule activity and freeze the account when three things come together: the payee account received transfers from 3 or more different accounts in the 15 minutes before this event, this transfer included; the customer is a student; and the account was opened less than 90 days ago. Once that matches, don\'t check any further rules.',
  ALL(F("f.senders_15m", "gte", 3), F("event.customer.segment", "eq", "STUDENT"),
      F("event.customer.account_age_days", "lt", 90)), D, MULE, True, True)
R('Hold it for the analysts as a social engineering scam whenever both of these hold: either the customer is aged 60 or more or the customer is one of our elderly customers; and the amount is 20000 Taka or more. Keep checking the rest.',
  ALL(ANY(F("event.customer.age_band", "eq", "60+"), F("event.customer.segment", "eq", "ELDERLY")),
      F("event.amount", "gte", 20000)), H, SES)
R('If any one of these is true: the rail is RTGS, the amount is 200000 Taka or more, or the payee\'s bank is "Unknown Bank", hold it with no fraud reason and keep checking the rest.',
  ANY(F("event.rail", "eq", "RTGS"), F("event.amount", "gte", 200000), F("event.counterparty.bank", "eq", "Unknown Bank")), H, NONE)
R('Approve it with no fraud reason and don\'t check any further rules when all of these hold: whether it\'s a transfer to a payee the customer has never paid before is false; the customer first paid this payee 180 days ago or more; and the amount is less than 10000 Taka.',
  ALL(F("counterparty.is_new", "eq", False), F("counterparty.first_seen_days", "gte", 180), F("event.amount", "lt", 10000)), A, NONE, False, True)
R('If it is not the case that either the place this event was made is "Dhaka" or the customer\'s home district is "Dhaka", hold it with no fraud reason and keep checking the rest.',
  NOT(ANY(F("event.geo", "eq", "Dhaka"), F("event.customer.home_geo", "eq", "Dhaka"))), H, NONE)
R('If it is not the case that both the card payment was made online and the merchant\'s country is "BD", decline it as card testing and keep checking the rest.',
  NOT(ALL(F("event.entry_mode", "eq", "ONLINE"), F("event.merchant.country", "eq", "BD"))), D, CT)
R('If both the customer was last active 180 days or more before tonight and it is not the case that the customer\'s latest successful login was 1440 minutes ago or less, decline it as a dormant reactivation, freeze the account, and don\'t check any further rules.',
  ALL(F("event.customer.last_active_days", "gte", 180), NOT(F("f.mins_since_login", "lte", 1440))), D, DR, True, True)
R('Look for four things together: the customer was last active 400 days or more before tonight; the amount as a percentage of the customer\'s average monthly outgoing amount is 500 or more; either the customer\'s latest device change was 60 minutes ago or less or the customer\'s latest password reset was 60 minutes ago or less; and whether this event was made at the customer\'s home place is false. When all four hold, decline it as a dormant reactivation and freeze the account, and don\'t check any further rules.',
  ALL(F("event.customer.last_active_days", "gte", 400), F("txn.amount_pct_of_monthly_avg", "gte", 500),
      ANY(F("f.mins_since_device_change", "lte", 60), F("f.mins_since_reset", "lte", 60)),
      F("txn.geo_is_home", "eq", False)), D, DR, True, True)
R('Hold it as card testing and keep checking the rest if either both the card payment was made online and the same card made 2 or more earlier card payments of 100 Taka or less in the 10 minutes before this one, or both the merchant\'s country is none of these: "BD" and the amount is 5000 Taka or more.',
  ANY(ALL(F("event.entry_mode", "eq", "ONLINE"), F("f.small_card_10m", "gte", 2)),
      ALL(F("event.merchant.country", "not_in", ["BD"]), F("event.amount", "gte", 5000))), H, CT)
R('If all of these are true: the event is a transfer; any one of these is true: the rail is NPSB, the rail is BEFTN; and it is not the case that the payee\'s bank is "Byte City Bank", hold it for the analysts as mule activity and keep checking the rest.',
  ALL(F("event.type", "eq", "TRANSFER"), ANY(F("event.rail", "eq", "NPSB"), F("event.rail", "eq", "BEFTN")),
      NOT(F("event.counterparty.bank", "eq", "Byte City Bank"))), H, MULE)
R('Decline it as a social engineering scam, freeze the account and don\'t check any further rules if both of these hold: the customer is from an expat family, and any one of these: the memo contains any of these, ignoring case: "customs", "parcel"; the payee\'s name contains any of these, ignoring case: "DHL"; or the customer added this payee as a beneficiary 10 minutes ago or less.',
  ALL(F("event.customer.segment", "eq", "EXPAT_FAMILY"),
      ANY(F("event.memo", "contains_any", ["customs", "parcel"]),
          F("event.counterparty.name", "contains_any", ["DHL"]),
          F("counterparty.mins_since_beneficiary_add", "lte", 10))), D, SES, True, True)
# 4-level nesting
R('If either the customer\'s latest SIM swap was 120 minutes ago or less, or it is not the case that both the customer logged in successfully 30 minutes ago or less and either the device used is "D-home1" or whether this event was made at the customer\'s home place is true, then hold it for the analysts as an account takeover and keep checking the rest.',
  ANY(F("f.mins_since_sim_swap", "lte", 120),
      NOT(ALL(F("f.mins_since_login", "lte", 30),
              ANY(F("event.device_id", "eq", "D-home1"), F("txn.geo_is_home", "eq", True))))), H, ATO)
R('Decline it as mule activity and keep checking the rest when any one of these: first, both the event is an MFS cash-out and the same account made 2 or more MFS cash-outs in the 10 minutes before this one; second, all of these: the event is a transfer, the payee account received transfers from 4 or more different accounts in the 60 minutes before this event, not counting this transfer, and either the customer is a student or the account was opened less than 60 days ago.',
  ANY(ALL(F("event.type", "eq", "MFS_CASHOUT"), F("f.cashouts_10m", "gte", 2)),
      ALL(F("event.type", "eq", "TRANSFER"), F("f.payers_60m", "gte", 4),
          ANY(F("event.customer.segment", "eq", "STUDENT"), F("event.customer.account_age_days", "lt", 60)))), D, MULE)
R('It is not the case that the rail is none of these: RTGS. When that holds, approve it with no fraud reason and keep checking the rest.',
  NOT(F("event.rail", "not_in", ["RTGS"])), A, NONE)
R('Two things together: the hour on the Dhaka clock is 0 or more, and the hour on the Dhaka clock is 5 or less. Then hold it with no fraud reason and keep checking the rest.',
  ALL(F("txn.hour", "gte", 0), F("txn.hour", "lte", 5)), H, NONE)
R('Approve it with no fraud reason and don\'t check any further rules if the kind of bill is one of these: "ELECTRICITY", "GAS", "WATER" and the amount is no more than 5000 Taka.',
  ALL(F("event.biller_category", "in", ["ELECTRICITY", "GAS", "WATER"]), F("event.amount", "lte", 5000)), A, NONE, False, True)
R('If both the customer\'s latest password reset was by "SMS_OTP" and the customer\'s latest password reset was less than 15 minutes ago, hold it as an account takeover and keep checking the rest.',
  ALL(F("f.last_reset_method", "eq", "SMS_OTP"), F("f.mins_since_reset", "lt", 15)), H, ATO)
R('Hold it as mule activity, and keep checking the rest, if either the account sent 3 or more ' + OUT4 + ' in the 30 minutes before this one or the total amount of the account\'s ' + OUT4 + ' in the 30 minutes before this event, this one included, is 70000 Taka or more.',
  ANY(F("f.out_count_30m", "gte", 3), F("f.out_sum_30m_inc", "gte", 70000)), H, MULE)
R('If the account sent 3 or more ' + OUT4 + ' in the 60 minutes before this one and the total amount of the account\'s ' + OUT4 + ' in the 60 minutes before this one is 90000 Taka or more, decline it as an account takeover, freeze the account, and don\'t check any further rules.',
  ALL(F("f.out_cnt_60m", "gte", 3), F("f.out_sum_60m", "gte", 90000)), D, ATO, True, True)
R('When the same card made more than 2 earlier card payments in the 5 minutes before this event and more than 5 earlier card payments in the 15 minutes before this event, decline it as card testing, freeze the account, and don\'t check any further rules.',
  ALL(F("f.card_cnt_5m", "gt", 2), F("f.card_txn_15m", "gt", 5)), D, CT, True, True)
R('If either the same card made 3 or more earlier card payments in the 10 minutes before this one or the same card made 6 or more earlier card payments in the 30 minutes before this one, hold it as card testing and keep checking the rest.',
  ANY(F("f.card_count_10m", "gte", 3), F("f.card_30m", "gte", 6)), H, CT)
R('Hold it with no fraud reason and keep checking the rest when both the largest card payment on the same card in the 120 minutes before this event, this one included, is 50000 Taka or more and the merchant sells "JEWELLERY".',
  ALL(F("f.card_max_120m", "gte", 50000), F("event.merchant.category", "eq", "JEWELLERY")), H, NONE)
R('If the customer logged in from 2 or more different devices in the 60 minutes before this event and the new device from the customer\'s latest device change is something other than "D-old7", hold it for the analysts as an account takeover and keep checking the rest.',
  ALL(F("f.devices_60m", "gte", 2), F("f.new_device", "neq", "D-old7")), H, ATO)
R('If the customer\'s latest failed login was less than 5 minutes ago and the customer\'s latest successful login was 2 minutes ago or less, decline it as an account takeover and don\'t check any further rules.',
  ALL(F("f.mins_since_fail", "lt", 5), F("f.mins_since_login", "lte", 2)), D, ATO, False, True)
R('Decline it as an account takeover and keep checking the rest when either the same device had 2 or more failed logins in the 30 minutes before this event or the customer had 4 or more failed logins in the 25 minutes before this event.',
  ANY(F("f.dev_fail_30m", "gte", 2), F("f.failed_25m", "gte", 4)), D, ATO)
R('If the memo of the account\'s latest earlier transfer or MFS cash-out contains any of these, ignoring case: "invest", "bonus", "লাভ", and the memo of the account\'s latest earlier transfer is none of these: "rent", "Salary", hold it as a social engineering scam and keep checking the rest.',
  ALL(F("f.last_out_memo", "contains_any", ["invest", "bonus", "লাভ"]), F("f.last_memo", "not_in", ["rent", "Salary"])), H, SES)
R('If the memo of this account\'s latest earlier transfer is missing or null, hold it with no fraud reason and keep checking the rest.',
  F("f.last_memo", "is_missing", None), H, NONE)
R('When both the total of the account\'s earlier transfers to payees it had never paid before, in the 90 minutes before this event, is more than 30000 Taka and it\'s a transfer to a payee the customer has never paid before, decline it as a social engineering scam and keep checking the rest.',
  ALL(F("f.out_new_sum_90m", "gt", 30000), F("counterparty.is_new", "eq", True)), D, SES)
R('If the total of the account\'s ' + OUT4 + ' in the 90 minutes before this one is 100000 Taka or more and the customer\'s average monthly outgoing amount is less than 20000 Taka, hold it as an account takeover and keep checking the rest.',
  ALL(F("f.out_sum_90m", "gte", 100000), F("event.customer.avg_monthly_out", "lt", 20000)), H, ATO)
R('If the total amount of this customer\'s earlier transfers and logins in the 60 minutes before this event is 0, approve it with no fraud reason and keep checking the rest.',
  F("f.cust_amt_60m", "eq", 0), A, NONE)
R('Hold it as mule activity and keep checking the rest when the same device made 1 or more earlier transfers or MFS cash-outs of at least 10000 Taka each in the 60 minutes before this event and 2 or more different customers logged in or made transfers from the same device in the 60 minutes before this event.',
  ALL(F("f.dev_big_60m", "gte", 1), F("f.dev_people_60m", "gte", 2)), H, MULE)
R('If the customer took out 2 or more MFS cash-outs in the 60 minutes before this event and the largest earlier MFS cash-out from the same account in the 45 minutes before this event is 10000 Taka or more, decline it as mule activity and don\'t check any further rules.',
  ALL(F("f.cash_count_60m", "gte", 2), F("f.cash_max_45m", "gte", 10000)), D, MULE, False, True)
R('If the number of different MFS agents among this account\'s MFS cash-outs in the 90 minutes before this event, this cash-out counted too, is more than 2 and the agent who paid this cash out is none of these: "AG-01", decline it as mule activity, freeze the account, and don\'t check any further rules.',
  ALL(F("f.agents_90m", "gt", 2), F("event.agent_id", "not_in", ["AG-01"])), D, MULE, True, True)
R('If the account paid 3 or more bills in the 20 minutes before this one, and the kind of bill is something other than "ELECTRICITY", hold it as card testing and keep checking the rest.',
  ALL(F("f.bills_20m", "gte", 3), F("event.biller_category", "neq", "ELECTRICITY")), H, CT)
R('If the payee account received transfers from 2 or more different accounts in the 30 minutes before this event, this transfer included, and the rail is INTERNAL, hold it as mule activity and keep checking the rest.',
  ALL(F("f.cp_senders_30m", "gte", 2), F("event.rail", "eq", "INTERNAL")), H, MULE)
R('If either the payee account received transfers from 3 or more different accounts in the 60 minutes before this event, this transfer included, or the bank\'s analysts have confirmed this payee as a fraudster, decline it as mule activity and don\'t check any further rules.',
  ANY(F("f.senders_to_cp_60m", "gte", 3), F("counterparty.confirmed_fraud", "eq", True)), D, MULE, False, True)
R('If the largest earlier transfer from the same account in the 60 minutes before this event is missing or null and the amount is 75000 Taka or more, hold it as an account takeover and keep checking the rest.',
  ALL(F("f.tr_max_60m", "is_missing", None), F("event.amount", "gte", 75000)), H, ATO)
R('If the account\'s latest earlier outgoing payment (a transfer, MFS cash-out, card payment or bill payment) was 10080 minutes ago or more and the customer was last active 30 days or more before tonight, hold it as a dormant reactivation and keep checking the rest.',
  ALL(F("f.mins_since_out", "gte", 10080), F("event.customer.last_active_days", "gte", 30)), H, DR)
R('If the account sent 2 or more ' + OUT4 + ' in the 15 minutes before this one, and the account sent at least 4 ' + OUT4 + ' in the 25 minutes before this one, hold it with no fraud reason and keep checking the rest.',
  ALL(F("f.out_count_15m", "gte", 2), F("f.out_count_25m", "gte", 4)), H, NONE)
R('If the account sent 2 or more ' + OUT4 + ' in the 20 minutes before this one and the total of the account\'s ' + OUT4 + ' in the 15 minutes before this one, not counting this one, is 10000 Taka or more, decline it as an account takeover and keep checking the rest.',
  ALL(F("f.out_count_20m", "gte", 2), F("f.out_sum_15m", "gte", 10000)), D, ATO)
R('If the total of the account\'s ' + OUT4 + ' in the 30 minutes before this one, not counting this one, is more than 40000 Taka and the amount is more than 40000 Taka, decline it as an account takeover and keep checking the rest.',
  ALL(F("f.out_sum_30m", "gt", 40000), F("event.amount", "gt", 40000)), D, ATO)

# ---------------- Outcome variety / phrasing variety ----------------
R('Approve it with no fraud reason and don\'t check any further rules when the customer is a salaried customer and the customer first paid this payee 30 days ago or more.',
  ALL(F("event.customer.segment", "eq", "SALARIED"), F("counterparty.first_seen_days", "gte", 30)), A, NONE, False, True)
R('When the customer is a business customer and the amount is 500000 Taka or more, hold it for the analysts with no fraud reason. Keep checking the rest.',
  ALL(F("event.customer.segment", "eq", "BUSINESS"), F("event.amount", "gte", 500000)), H, NONE)
R('If the customer\'s segment is general, approve it with no fraud reason and keep checking the rest.',
  F("event.customer.segment", "eq", "GENERAL"), A, NONE)
R('If the customer\'s age band is 46-59, hold it as a social engineering scam and keep checking the rest.',
  F("event.customer.age_band", "eq", "46-59"), H, SES)
R('If the customer\'s age band is something other than 36-45, approve it with no fraud reason and keep checking the rest.',
  F("event.customer.age_band", "neq", "36-45"), A, NONE)
R('Decline it as a dormant reactivation and keep checking the rest. That is for when the customer was last active more than 730 days before tonight.',
  F("event.customer.last_active_days", "gt", 730), D, DR)
R('Here is the rule: the amount is more than 0 Taka. Approve it with no fraud reason, and don\'t check any further rules.',
  F("event.amount", "gt", 0), A, NONE, False, True)
R('Whenever the hour on the Dhaka clock is 23, hold it for the analysts with no fraud reason; keep checking the rest.',
  F("txn.hour", "eq", 23), H, NONE)
R('If the hour on the Dhaka clock is not equal to 12, approve it with no fraud reason and keep checking the rest.',
  F("txn.hour", "neq", 12), A, NONE)
R('If the payee\'s name is "Rakib Traders", decline it as mule activity and freeze the account, and don\'t check any further rules.',
  F("event.counterparty.name", "eq", "Rakib Traders"), D, MULE, True, True)
R('If the payee\'s account is none of these: "A-201", "A-202", and it was sent by the bank\'s internal rail, hold it with no fraud reason and keep checking the rest.',
  ALL(F("event.counterparty.account_id", "not_in", ["A-201", "A-202"]), F("event.rail", "eq", "INTERNAL")), H, NONE)
R('If the place where this event was made contains any of these, ignoring case: "border", "Benapole", hold it as mule activity and keep checking the rest.',
  F("event.geo", "contains_any", ["border", "Benapole"]), H, MULE)
R('If the device used is none of these: "D-1", "D-2", "D-3", hold it as an account takeover and keep checking the rest.',
  F("event.device_id", "not_in", ["D-1", "D-2", "D-3"]), H, ATO)
R('If the card used is one of these: "CARD-1", "CARD-2", decline it as card testing, freeze the account and don\'t check any further rules.',
  F("event.card_id", "in", ["CARD-1", "CARD-2"]), D, CT, True, True)
R('If the merchant\'s category is something other than "GROCERY", hold it as card testing and keep checking the rest.',
  F("event.merchant.category", "neq", "GROCERY"), H, CT)
R('If the card was used at a point of sale and the merchant\'s country is one of these: "BD", approve it with no fraud reason and don\'t check any further rules.',
  ALL(F("event.entry_mode", "eq", "POS"), F("event.merchant.country", "in", ["BD"])), A, NONE, False, True)
R('If how the card was used is something other than online, approve it with no fraud reason and keep checking the rest.',
  F("event.entry_mode", "neq", "ONLINE"), A, NONE)
R('If the kind of bill contains any of these, ignoring case: "mobile", "internet", hold it with no fraud reason and keep checking the rest.',
  F("event.biller_category", "contains_any", ["mobile", "internet"]), H, NONE)
R('If the payee\'s bank is none of these: "Byte City Bank", and the amount is 25000 Taka or more, hold it as a social engineering scam and keep checking the rest.',
  ALL(F("event.counterparty.bank", "not_in", ["Byte City Bank"]), F("event.amount", "gte", 25000)), H, SES)
R('If the rail is BEFTN, decline it with no fraud reason and keep checking the rest.',
  F("event.rail", "eq", "BEFTN"), D, NONE)
R('If it was sent by NPSB and the amount is 9999 Taka or less, approve it with no fraud reason and keep checking the rest.',
  ALL(F("event.rail", "eq", "NPSB"), F("event.amount", "lte", 9999)), A, NONE)
R('If the event is a card payment, the amount is less than 50 Taka, and the merchant\'s country is something other than "BD", decline it as card testing and keep checking the rest.',
  ALL(F("event.type", "eq", "CARD_TXN"), F("event.amount", "lt", 50), F("event.merchant.country", "neq", "BD")), D, CT)
R('If the event is a bill payment, approve it with no fraud reason and don\'t check any further rules.',
  F("event.type", "eq", "BILL_PAY"), A, NONE, False, True)
R('If the event is a transfer and its memo contains any of these, ignoring case: "Police", "court", "মামলা", hold it for the analysts as a social engineering scam and keep checking the rest.',
  ALL(F("event.type", "eq", "TRANSFER"), F("event.memo", "contains_any", ["Police", "court", "মামলা"])), H, SES)
R('If the memo is something other than "family support", hold it with no fraud reason and keep checking the rest.',
  F("event.memo", "neq", "family support"), H, NONE)
R('If the memo is one of these: "Ammu", "abbu er medicine", approve it with no fraud reason and keep checking the rest.',
  F("event.memo", "in", ["Ammu", "abbu er medicine"]), A, NONE)
R('If it is not the case that the memo is missing or null, hold it with no fraud reason and keep checking the rest.',
  NOT(F("event.memo", "is_missing", None)), H, NONE)
R("If the customer's home district is missing or null, hold it with no fraud reason and keep checking the rest.",
  F("event.customer.home_geo", "is_missing", None), H, NONE)
R('Hold it for the analysts as a dormant reactivation and keep checking the rest when the customer\'s account was opened 3650 days or more ago and the customer was last active 1000 days or more before tonight.',
  ALL(F("event.customer.account_age_days", "gte", 3650), F("event.customer.last_active_days", "gte", 1000)), H, DR)
R('If the customer\'s average monthly outgoing amount is more than 1000000 Taka, approve it with no fraud reason and don\'t check any further rules.',
  F("event.customer.avg_monthly_out", "gt", 1000000), A, NONE, False, True)
R('If the agent who paid the cash out is "AG-x9", hold it as mule activity and keep checking the rest.',
  F("event.agent_id", "eq", "AG-x9"), H, MULE)
R('If the source country of the incoming remittance is "AE", approve it with no fraud reason and keep checking the rest.',
  F("event.source_country", "eq", "AE"), A, NONE)
R('If the analysts\' verdict is FRAUD, approve it with no fraud reason and keep checking the rest.',
  F("event.verdict", "eq", "FRAUD"), A, NONE)
R('If whether the login worked is false, hold it with no fraud reason and keep checking the rest.',
  F("event.success", "eq", False), H, NONE)
R('If how the password was reset is "SMS_OTP", hold it as an account takeover and keep checking the rest.',
  F("event.method", "eq", "SMS_OTP"), H, ATO)
R('If who paid the salary is "Rakib Garments", approve it with no fraud reason and keep checking the rest.',
  F("event.source", "eq", "Rakib Garments"), A, NONE)
# segments/age bands plain words
R("If either the customer is a business customer or the customer's age band is 36-45, hold it with no fraud reason and keep checking the rest.",
  ANY(F("event.customer.segment", "eq", "BUSINESS"), F("event.customer.age_band", "eq", "36-45")), H, NONE)
R('If the customer is aged 18 to 25 and the amount is 30000 Taka or more, hold it as mule activity and keep checking the rest.',
  ALL(F("event.customer.age_band", "eq", "18-25"), F("event.amount", "gte", 30000)), H, MULE)
R('If the customer\'s segment is none of these: elderly customers, students, approve it with no fraud reason and keep checking the rest.',
  F("event.customer.segment", "not_in", ["ELDERLY", "STUDENT"]), A, NONE)
R('If the customer\'s age band is one of these: 60+, hold it for the analysts as a social engineering scam and keep checking the rest.',
  F("event.customer.age_band", "in", ["60+"]), H, SES)
# txn.amount_pct, balance mixes
R('If the amount as a percentage of the customer\'s average monthly outgoing amount is more than 1000 and the balance the customer could still spend just before this event is 100000 Taka or more, decline it as a dormant reactivation and don\'t check any further rules.',
  ALL(F("txn.amount_pct_of_monthly_avg", "gt", 1000), F("account.balance", "gte", 100000)), D, DR, False, True)
R('If the balance the customer could still spend just before this event is no more than 500 Taka, approve it with no fraud reason and keep checking the rest.',
  F("account.balance", "lte", 500), A, NONE)
R('If the hour on the Dhaka clock is none of these: the number 9, the number 10, the number 11, hold it with no fraud reason and keep checking the rest.',
  F("txn.hour", "not_in", [9, 10, 11]), H, NONE)
R('If the hour on the Dhaka clock is one of these: 1, 2, 3, 4, hold it as an account takeover and keep checking the rest.',
  F("txn.hour", "in", [1, 2, 3, 4]), H, ATO)
R('If the number of days since the customer first paid this payee is missing or null, hold it with no fraud reason and keep checking the rest.',
  F("counterparty.first_seen_days", "is_missing", None), H, NONE)
R('If the minutes since this customer last added this payee as a beneficiary is missing or null and it\'s a transfer to a payee this customer has never paid before, hold it as a social engineering scam and keep checking the rest.',
  ALL(F("counterparty.mins_since_beneficiary_add", "is_missing", None), F("counterparty.is_new", "eq", True)), H, SES)
R('If it is not the case that the bank\'s analysts have confirmed this payee as a fraudster, approve it with no fraud reason and keep checking the rest.',
  NOT(F("counterparty.confirmed_fraud", "eq", True)), A, NONE)
R('If whether the bank\'s analysts have confirmed this payee as a fraudster is false, approve it with no fraud reason and keep checking the rest.',
  F("counterparty.confirmed_fraud", "eq", False), A, NONE)
R("If both the customer's SIM was swapped more than 30 minutes ago and the SIM swap was also less than 240 minutes ago, hold it for the analysts as an account takeover and keep checking the rest.",
  ALL(F("f.mins_since_sim_swap", "gt", 30), F("f.mins_since_sim_swap", "lt", 240)), H, ATO)
R('If it is not the case that any one of these: the customer\'s latest SIM swap was 1440 minutes ago or less; the customer\'s latest device change was 1440 minutes ago or less; the customer\'s latest password reset was 1440 minutes ago or less, approve it with no fraud reason and keep checking the rest.',
  NOT(ANY(F("f.mins_since_sim_swap", "lte", 1440), F("f.mins_since_device_change", "lte", 1440), F("f.mins_since_reset", "lte", 1440))), A, NONE)
R("If the customer's latest earlier password reset was done by a method that is something other than \"SMS_OTP\", hold it as an account takeover and keep checking the rest.",
  F("f.last_reset_method", "neq", "SMS_OTP"), H, ATO)
R('If the new device from the customer\'s latest device change is one of these: "D-9x01", "D-9x02", and the device used here is one of these: "D-9x01", "D-9x02", decline it as an account takeover, freeze the account, and don\'t check any further rules.',
  ALL(F("f.new_device", "in", ["D-9x01", "D-9x02"]), F("event.device_id", "in", ["D-9x01", "D-9x02"])), D, ATO, True, True)
R('If the new device from the customer\'s latest device change is missing or null, approve it with no fraud reason and keep checking the rest.',
  F("f.new_device", "is_missing", None), A, NONE)
# combos covering all reasons with HOLD/APPROVE + stop true
R('Hold it for the analysts as card testing and don\'t check any further rules if the amount is 1 Taka.',
  F("event.amount", "eq", 1), H, CT, False, True)
R('Approve it as a dormant reactivation and keep checking the rest if the customer was last active 0 days before tonight.',
  F("event.customer.last_active_days", "eq", 0), A, DR)
R('Approve it as mule activity and don\'t check any further rules when the amount is 777 Taka.',
  F("event.amount", "eq", 777), A, MULE, False, True)
R('Hold it as a dormant reactivation and don\'t check any further rules when the customer was last active 90 days or more before tonight and the account\'s latest earlier outgoing payment (a transfer, MFS cash-out, card payment or bill payment) is missing or null.',
  ALL(F("event.customer.last_active_days", "gte", 90), F("f.mins_since_out", "is_missing", None)), H, DR, False, True)
R('Decline it with no fraud reason, freeze the account, and keep checking the rest, if the amount is more than 1000000 Taka.',
  F("event.amount", "gt", 1000000), D, NONE, True, False)
R('Decline it as card testing, and freeze the account. Keep checking the rest. The rule fires when the same card made 1 or more earlier card payments of 100 Taka or less in the 10 minutes before this one and the amount is 10000 Taka or more.',
  ALL(F("f.small_card_10m", "gte", 1), F("event.amount", "gte", 10000)), D, CT, True, False)

# ------------- double negation / not of neq ---------------
R('If it is not the case that the rail is something other than RTGS, hold it with no fraud reason and keep checking the rest.',
  NOT(F("event.rail", "neq", "RTGS")), H, NONE)
R('If it is not the case that both the amount is less than 100 Taka and it is not the case that the card payment was made online, hold it as card testing and keep checking the rest.',
  NOT(ALL(F("event.amount", "lt", 100), NOT(F("event.entry_mode", "eq", "ONLINE")))), H, CT)
R('If any one of these: all of an empty list of conditions are met, which is always true; the amount is 5 Taka or less, approve it with no fraud reason and keep checking the rest.',
  ANY(ALL(), F("event.amount", "lte", 5)), A, NONE)

json.dump(cases, open(sys.argv[1], "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print(len(cases))
