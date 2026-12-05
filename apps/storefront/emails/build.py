#!/usr/bin/env python3
"""OMGGamer transactional emails (light theme): one source for every template.

Run `python3 build.py`. It writes
  templates/<id>.html  email-ready HTML with {{placeholders}}
  preview.html         all emails side by side with sample data, desktop and phone width
Email-safe markup: tables, inline styles, no scripts; license keys are never put in an email.
"""
import base64, html, json, pathlib, re

ROOT = pathlib.Path(__file__).parent
SITE = "https://omggamer.com"
ORDERS, SUPPORT = "orders@omggamer.email", "support@omggamer.email"
# As published on omggamer.com (contact and about pages).
US_OFFICE = "XGamer Labs LLC, 32N Gould Street, Sheridan, Wyoming 82801, United States"
IN_OFFICE = "XGamer Labs Private Limited, 2nd Floor, 281/174 Rajpur Road, Dehradun, Uttarakhand, India 248009"
FONT = "font-family:Poppins,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;"

BG, CARD, PANEL, LINE = "#ffffff", "#ffffff", "#f8f6fd", "#e5e0f1"
TEXT, BODY, MUTED = "#140c26", "#3d3556", "#645d7e"
ACCENT, LINK = "#7c3aed", "#6d28d9"
GRAD = "linear-gradient(100deg,#7c3aed,#c026d3 55%,#e0115f)"
TONES = {  # badge: background, text, border
    "ok": ("#e9f9f1", "#0b6b47", "#b4e8d1"),
    "info": ("#f1ebfe", "#5b21b6", "#d9cbfb"),
    "warn": ("#fff7e3", "#8a5200", "#f6dc9c"),
    "bad": ("#fdecf1", "#a50f45", "#f6c3d3"),
}


def p(text, size=15, color=BODY, mt=0, mb=14, align="left", weight=400):
    return f'<p style="{FONT}margin:{mt}px 0 {mb}px;font-size:{size}px;line-height:1.65;color:{color};text-align:{align};font-weight:{weight}">{text}</p>'


def a(text, url, color=LINK):
    return f'<a href="{url}" style="color:{color};text-decoration:underline">{text}</a>'


def badge(text, tone):
    bg, fg, bd = TONES[tone]
    return f'<span style="{FONT}display:inline-block;padding:6px 14px;border-radius:999px;background:{bg};color:{fg};border:1px solid {bd};font-size:12px;font-weight:600;letter-spacing:.02em">{text}</span>'


def button(text, url):
    return (f'<table role="presentation" cellpadding="0" cellspacing="0" align="center" style="margin:8px auto 18px"><tr>'
            f'<td align="center" bgcolor="{ACCENT}" style="border-radius:14px;background-color:{ACCENT};background-image:{GRAD}">'
            f'<a href="{url}" style="{FONT}display:inline-block;padding:15px 34px;font-size:15px;font-weight:700;color:#ffffff;text-decoration:none;border-radius:14px">{text}</a>'
            f'</td></tr></table>')


def link_fallback(url):
    return p(f'If the button does not work, copy this address into your browser:<br>{a(url, url)}', 12, MUTED, 0, 8, "center")


def panel(inner, pad=18):
    return (f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin:0 0 16px;background:{PANEL};border:1px solid {LINE};border-radius:16px">'
            f'<tr><td style="padding:{pad}px">{inner}</td></tr></table>')


def title(text):
    return f'<p style="{FONT}margin:0 0 12px;font-size:12px;font-weight:700;letter-spacing:.08em;text-transform:uppercase;color:{MUTED}">{text}</p>'


def rows(pairs, strong_last=False):
    out = []
    for n, (k, v) in enumerate(pairs):
        last = strong_last and n == len(pairs) - 1
        border = f"border-top:1px solid {LINE};padding-top:12px;" if last else ""
        size, weight = (18, 700) if last else (14, 500)
        out.append(f'<tr><td style="{FONT}{border}padding-bottom:8px;font-size:14px;color:{TEXT if last else MUTED};vertical-align:top">{k}</td>'
                   f'<td align="right" style="{FONT}{border}padding-bottom:8px;font-size:{size}px;font-weight:{weight};color:{TEXT};vertical-align:top;padding-left:16px">{v}</td></tr>')
    return f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0">{"".join(out)}</table>'


def facts(pairs, heading="Details"):
    return panel(title(heading) + rows(pairs))


def item():
    """One order line; the sender repeats it per product."""
    chips = "".join(f'<span style="{FONT}display:inline-block;margin:6px 6px 0 0;padding:3px 9px;border-radius:8px;border:1px solid {LINE};font-size:11px;color:{BODY}">{c}</span>'
                    for c in ("{{item_platform}}", "{{item_region}}", "{{item_type}}"))
    return ('<!-- item: repeat for every product -->'
            f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin-bottom:14px"><tr>'
            f'<td width="76" valign="top"><img src="{{{{item_image}}}}" width="64" height="84" alt="" style="display:block;width:64px;height:84px;object-fit:cover;border-radius:10px;background:{LINE}"></td>'
            f'<td valign="top"><p style="{FONT}margin:0;font-size:14px;font-weight:600;line-height:1.45;color:{TEXT}">{{{{item_name}}}}</p>{chips}'
            f'<p style="{FONT}margin:8px 0 0;font-size:13px;color:{MUTED}">Qty {{{{item_qty}}}}</p></td>'
            f'<td valign="top" align="right" style="{FONT}font-size:15px;font-weight:700;color:{TEXT};white-space:nowrap;padding-left:10px">{{{{item_total}}}}</td>'
            '</tr></table><!-- /item -->')


def wrap_totals(pairs):
    table = rows(pairs, True)
    return f"<!--totals-->{table}<!--/totals-->" if pairs == totals() else table


def order_block(lines, heading="Your order"):
    return panel(title(f"{heading} &middot; #{{{{order_number}}}}") + item() +
                 f'<div style="border-top:1px solid {LINE};padding-top:14px">{wrap_totals(lines)}</div>')


def totals():
    return [("Subtotal", "{{subtotal}}"), ("Discount", "&minus;{{discount}}"), ("Service fee", "{{service_fee}}"),
            ("Wallet credit used", "&minus;{{wallet_used}}"), ("Total paid", "{{total}}")]


def order_meta():
    return facts([("Order date", "{{order_date}}"), ("Payment method", "{{payment_method}}"), ("Billing email", "{{billing_email}}")], "Payment")


def tracker(done):
    """Placed -> Paid -> Delivered; `done` steps are lit."""
    cells = []
    for n, label in enumerate(("Order placed", "Payment received", "Delivered")):
        on = n < done
        cells.append(f'<td width="33%" valign="top" style="padding:0 4px"><div style="height:5px;border-radius:5px;background-color:{ACCENT if on else LINE};{"background-image:" + GRAD if on else ""};font-size:0;line-height:0">&nbsp;</div>'
                     f'<p style="{FONT}margin:8px 0 0;font-size:11px;font-weight:{600 if on else 400};color:{TEXT if on else MUTED};text-align:center">{label}</p></td>')
    return f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin:4px 0 22px"><tr>{"".join(cells)}</tr></table>'


def steps(items, heading):
    out = "".join(f'<tr><td width="38" valign="top" style="padding-bottom:12px"><div style="{FONT}width:26px;height:26px;border-radius:9px;background:{ACCENT};color:#fff;font-size:13px;font-weight:700;line-height:26px;text-align:center">{n}</div></td>'
                  f'<td valign="top" style="{FONT}padding-bottom:12px;font-size:14px;line-height:1.6;color:{BODY}">{t}</td></tr>' for n, t in enumerate(items, 1))
    return panel(title(heading) + f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0">{out}</table>')


def note(text, tone="info"):
    bg, fg, bd = TONES[tone]
    return f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin:0 0 16px"><tr><td style="{FONT}padding:14px 16px;border-radius:14px;background:{bg};border:1px solid {bd};font-size:13px;line-height:1.6;color:{fg}">{text}</td></tr></table>'


def code_box(label, value):
    return panel(f'<p style="{FONT}margin:0 0 8px;font-size:12px;color:{MUTED};text-align:center">{label}</p>'
                 f'<p style="margin:0;font-family:\'SFMono-Regular\',Consolas,Menlo,monospace;font-size:28px;font-weight:700;letter-spacing:.18em;color:{TEXT};text-align:center">{value}</p>', 22)


def layout(m):
    sender = ORDERS if m["from"] == "orders" else SUPPORT
    help_html = panel(
        f'<p style="{FONT}margin:0 0 4px;font-size:15px;font-weight:700;color:{TEXT}">Need help?</p>'
        + p(f'Reply to this email or write to {a(SUPPORT, "mailto:" + SUPPORT)}.'
            + (' Quote order #{{order_number}}.' if m.get("order") else ""), 13, MUTED, 0, 8)
        + p(f'{a("Help and contact", SITE + "/contact/")} &nbsp;&middot;&nbsp; {a("Refund policy", SITE + "/refund-policy/")} &nbsp;&middot;&nbsp; {a("Buyer protection", SITE + "/buyer-protection/")}', 13, MUTED, 0, 0))
    safety = p("OMGGamer never asks for your password, card number or product keys by email.", 12, MUTED, 4, 16, "center")
    social = " &nbsp;&middot;&nbsp; ".join(a(n, u, MUTED) for n, u in (("Instagram", "https://www.instagram.com/itsomggamer"), ("Facebook", "https://www.facebook.com/itsomggamer"), ("TikTok", "https://www.tiktok.com/@itsomggamer")))
    legal = " &nbsp;&middot;&nbsp; ".join(a(n, SITE + u, MUTED) for n, u in (("Terms", "/terms-and-conditions/"), ("Privacy", "/privacy-policy/"), ("Legal notice", "/legal-notice/")))
    footer = (p(social, 12, MUTED, 0, 10, "center") + p(legal, 12, MUTED, 0, 12, "center")
              + p(f'{m["why"]} This is a service message about your account or order, not marketing.<br>Sent by {sender}', 11, MUTED, 0, 8, "center")
              + p(f'&copy; {{{{year}}}} OMGGamer, run by XGamer Labs', 11, MUTED, 0, 8, "center")
              + p(f'<strong>Main office (US)</strong><br>{US_OFFICE}', 11, MUTED, 0, 8, "center")
              + p(f'<strong>India office</strong><br>{IN_OFFICE}', 11, MUTED, 0, 0, "center"))
    return f'''<!doctype html>
<html lang="en" dir="ltr">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="light">
<meta name="supported-color-schemes" content="light">
<title>{m["subject"]}</title>
<style>@media (max-width:620px){{.wrap{{width:100%!important}}.pad{{padding-left:18px!important;padding-right:18px!important}}h1{{font-size:23px!important}}}}</style>
</head>
<body style="margin:0;padding:0;background:{BG};">
<div style="display:none;max-height:0;overflow:hidden;mso-hide:all">{m["preheader"]}&#8199;&#847; &#8199;&#847; &#8199;&#847; &#8199;&#847; &#8199;&#847; </div>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" bgcolor="{BG}" style="background:{BG}"><tr><td align="center" style="padding:24px 10px">
<table role="presentation" class="wrap" width="600" cellpadding="0" cellspacing="0" style="width:600px;max-width:600px">
<tr><td align="center" style="padding:6px 0 20px"><a href="{SITE}"><img src="{{{{logo_url}}}}" width="168" alt="OMGGamer" style="display:block;width:168px;height:auto;border:0;{FONT}color:{TEXT};font-size:22px;font-weight:700"></a></td></tr>
<tr><td bgcolor="{CARD}" style="background:{CARD};border:1px solid {LINE};border-radius:22px;overflow:hidden">
<div style="height:6px;background-color:{ACCENT};background-image:{GRAD};border-radius:22px 22px 0 0;font-size:0;line-height:0">&nbsp;</div>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr><td class="pad" style="padding:30px 34px 14px">
<div style="text-align:center;margin-bottom:14px">{badge(m["badge"], m["tone"])}</div>
<h1 style="{FONT}margin:0 0 12px;font-size:27px;line-height:1.25;color:{TEXT};text-align:center;font-weight:700">{m["heading"]}</h1>
{p("Hi {{customer_name}},", 15, TEXT, 8, 8)}
{m["body"]}
{help_html}
{safety}
</td></tr></table>
</td></tr>
<tr><td class="pad" style="padding:22px 24px 8px">{footer}</td></tr>
</table>
</td></tr></table>
</body>
</html>
'''


KEYS, ORDER_URL, ACC = SITE + "/account/keys/", SITE + "/account/orders/", SITE + "/account/"
WHY_ORDER = "You get this email because an order was placed on omggamer.com with this address."
WHY_ACC = "You get this email because this address is used for an OMGGamer account."
WHY_PRO = "You get this email because you have an OMG PRO membership."


def mail(id, group, name, sender, subject, preheader, badge_text, tone, heading, body, why, order=False):
    return {"id": id, "group": group, "name": name, "from": sender, "subject": subject, "preheader": preheader,
            "badge": badge_text, "tone": tone, "heading": heading, "body": body, "why": why, "order": order}


MAILS = [
    # ---------------------------------------------------------------- orders
    mail("order-confirmation", "Orders", "Order confirmation", "orders",
         "Order #{{order_number}} confirmed", "We received your payment. Your key will appear in your account.",
         "Payment received", "info", "Thanks, your order is confirmed",
         p("We have your payment and we are preparing your order. When it is ready, your key appears in your OMGGamer account. We will email you at that moment.")
         + tracker(2) + order_block(totals()) + order_meta() + button("View your order", ORDER_URL)
         + note("For your security, product keys are never sent by email. You find them only in your account."), WHY_ORDER, True),
    mail("order-completed", "Orders", "Order completed (key ready)", "orders",
         "Your key is ready: order #{{order_number}}", "Sign in to your account to view and redeem your key.",
         "Completed", "ok", "Your order is ready",
         p("Good news: your order is complete. <strong style=\"color:#140c26\">Your key is waiting in your account</strong>, ready to view and redeem.")
         + button("View my key", KEYS) + tracker(3)
         + steps(["Sign in and open " + a("My keys", KEYS) + ".", "Reveal the key and copy it.", "Redeem it on {{item_platform}}. " + a("Activation guide", "{{activation_guide_url}}")], "How to redeem")
         + order_block(totals())
         + note("Check that your account region matches <strong>{{item_region}}</strong> before redeeming. Once a key is revealed it cannot be returned unless it is faulty.", "warn"), WHY_ORDER, True),
    mail("payment-failed", "Orders", "Payment failed", "orders",
         "Payment did not go through for order #{{order_number}}", "No money was taken. You can try again.",
         "Payment failed", "bad", "Your payment did not go through",
         p("We could not take payment for your order, so nothing has been delivered yet. You can try again with the same or another payment method.")
         + facts([("Reason", "{{failure_reason}}"), ("Payment method", "{{payment_method}}"), ("Amount", "{{total}}")], "What happened")
         + button("Try the payment again", "{{retry_url}}") + order_block([("Total due", "{{total}}")])
         + note("If your bank shows a pending charge, it is normally released automatically by the bank."), WHY_ORDER, True),
    mail("order-review", "Orders", "Order held for a security check", "orders",
         "We are checking order #{{order_number}}", "A quick security check before we deliver.",
         "Security check", "warn", "Your order needs a quick check",
         p("To protect you and the store, this order is being reviewed before delivery. You do not need to pay again.")
         + steps(["Our team reviews the order.", "If we need anything, we write to you from " + SUPPORT + ".", "Once cleared, your key appears in your account."], "What happens next")
         + order_block(totals()) + button("View order status", ORDER_URL), WHY_ORDER, True),
    mail("order-cancelled", "Orders", "Order cancelled", "orders",
         "Order #{{order_number}} has been cancelled", "What was cancelled and what happens to your payment.",
         "Cancelled", "bad", "Your order was cancelled",
         p("Your order has been cancelled and no key will be delivered for it.")
         + facts([("Reason", "{{cancel_reason}}"), ("Cancelled on", "{{event_date}}"), ("Money", "{{money_status}}")], "Cancellation")
         + order_block([("Order total", "{{total}}")], "Cancelled order") + button("Browse the store", SITE), WHY_ORDER, True),
    mail("refund", "Orders", "Refund issued (full or partial)", "orders",
         "Refund of {{refund_amount}} for order #{{order_number}}", "Your refund is on its way.",
         "Refunded", "ok", "Your refund is on its way",
         p("We have issued a refund of <strong style=\"color:#140c26\">{{refund_amount}}</strong>.")
         + facts([("Refund amount", "{{refund_amount}}"), ("Refund type", "{{refund_type}}"), ("Sent to", "{{refund_method}}"), ("Issued on", "{{event_date}}"), ("Reference", "{{refund_reference}}"), ("Reason", "{{refund_reason}}")], "Refund details")
         + order_block([("Order total", "{{total}}"), ("Refunded", "{{refund_amount}}")], "Order")
         + note("Refunds go back to the original payment method, in the currency you paid. Card refunds normally appear within 5&ndash;10 working days.")
         + button("View order", ORDER_URL), WHY_ORDER, True),
    mail("key-issue", "Orders", "Key problem: replacement or check", "orders",
         "Update on the key from order #{{order_number}}", "The result of your key report.",
         "Key report", "info", "We have an update on your key",
         p("{{resolution_message}}")
         + facts([("Report", "{{ticket_number}}"), ("Status", "{{ticket_status}}"), ("Resolution", "{{resolution}}")], "Your report")
         + button("Open my keys", KEYS)
         + note("Checking a key with our partner usually takes 1&ndash;3 working days."), WHY_ORDER, True),
    # ---------------------------------------------------------------- pre-orders
    mail("preorder-confirmed", "Pre-orders", "Pre-order booked (10% deposit)", "orders",
         "Pre-order booked: order #{{order_number}}", "Your deposit is in and your price is locked.",
         "Pre-order booked", "info", "Your pre-order is booked",
         p("This item is out of stock right now. You have booked it with a 10% deposit, and <strong style=\"color:#140c26\">your price is locked</strong>.")
         + order_block([("Locked price", "{{full_price}}"), ("Deposit paid (10%)", "{{deposit}}"), ("Balance to pay later", "{{balance}}")], "Pre-order")
         + steps(["We watch our suppliers for stock.", "When it is back, we email you a payment link for the balance.", "You have 7 days to pay. Your key then appears in your account."], "What happens next")
         + button("View pre-order", ORDER_URL), WHY_ORDER, True),
    mail("preorder-ready", "Pre-orders", "Back in stock: pay the balance", "orders",
         "It is back: pay the balance for order #{{order_number}}", "You have 7 days to complete your pre-order.",
         "Back in stock", "ok", "Your pre-order is back in stock",
         p("The item you booked is available. Pay the balance by <strong style=\"color:#140c26\">{{pay_by_date}}</strong> to get your key.")
         + order_block([("Locked price", "{{full_price}}"), ("Deposit paid", "&minus;{{deposit}}"), ("Balance due", "{{balance}}")], "Pre-order")
         + button("Pay {{balance}} now", "{{pay_url}}") + link_fallback("{{pay_url}}")
         + note("You can also choose wallet credit or a gift card for your deposit instead. If the balance is not paid within 7 days, the deposit moves to your OMGGamer wallet.", "warn"), WHY_ORDER, True),
    mail("preorder-wallet", "Pre-orders", "Deposit moved to wallet", "orders",
         "Your deposit is now wallet credit", "{{deposit}} has been added to your OMGGamer wallet.",
         "Wallet credit added", "info", "Your deposit is in your wallet",
         p("The pre-order from order #{{order_number}} is closed, and your deposit has been added to your wallet. You can use it on any order.")
         + facts([("Added", "{{deposit}}"), ("Reason", "{{wallet_reason}}"), ("Wallet balance", "{{wallet_balance}}")], "Wallet")
         + button("Open my wallet", ACC), WHY_ORDER, True),
    mail("gift-code", "Pre-orders", "Wallet top-up code / gift card", "orders",
         "Your OMGGamer gift code", "Your code for {{gift_value}} is in your account.",
         "Gift code", "info", "Your gift code is ready",
         p("A gift code worth <strong style=\"color:#140c26\">{{gift_value}}</strong> has been issued to you.")
         + facts([("Value", "{{gift_value}}"), ("Expires", "{{gift_expiry}}")], "Gift code") + button("View the code in my account", ACC), WHY_ORDER),
    # ---------------------------------------------------------------- account
    mail("welcome", "Account", "Account created (welcome)", "support",
         "Welcome to OMGGamer", "Your account is ready. Your orders and keys live here.",
         "Account created", "ok", "Welcome to OMGGamer",
         p("Your account is ready. It is where your orders, keys and wallet live.")
         + facts([("Email", "{{account_email}}"), ("Created", "{{event_date}}")], "Your account")
         + steps(["See every order and its status.", "View and copy your keys at any time.", "Use wallet credit and manage your details."], "In your account")
         + "<!--setpw-->" + button("Set your password", "{{set_password_url}}") + "<!--/setpw-->"
         + button("Go to my account", ACC) + note("Did not create this account? Write to " + SUPPORT + " and we will close it.", "warn"), WHY_ACC),
    mail("verify-email", "Account", "Verify email address", "support",
         "Confirm your email address", "One click to confirm your address.",
         "Action needed", "warn", "Confirm your email",
         p("Please confirm that this email address belongs to you.")
         + button("Confirm email", "{{verify_url}}") + link_fallback("{{verify_url}}")
         + note("This link expires in {{expiry_time}}. If you did not sign up, ignore this email."), WHY_ACC),
    mail("sign-in-code", "Account", "One-time sign-in code", "support",
         "Your OMGGamer sign-in code", "Use this code to finish signing in.",
         "Security code", "info", "Your sign-in code",
         p("Enter this code to finish signing in.") + code_box("One-time code", "{{otp_code}}")
         + note("The code expires in {{expiry_time}}. Never share it, not even with our team.", "warn"), WHY_ACC),
    mail("reset-password", "Account", "Reset password", "support",
         "Reset your OMGGamer password", "Choose a new password with this link.",
         "Password reset", "info", "Reset your password",
         p("We received a request to reset the password for <strong style=\"color:#140c26\">{{account_email}}</strong>.")
         + button("Choose a new password", "{{reset_url}}") + link_fallback("{{reset_url}}")
         + facts([("Requested", "{{event_date}}"), ("Device", "{{device}}"), ("Location", "{{location}}")], "Request")
         + note("This link expires in {{expiry_time}} and works once. If you did not ask for it, ignore this email: your password stays the same.", "warn"), WHY_ACC),
    mail("password-changed", "Account", "Password changed", "support",
         "Your password was changed", "If this was not you, act now.",
         "Security notice", "ok", "Your password was changed",
         p("The password for your account was changed.")
         + facts([("Changed", "{{event_date}}"), ("Device", "{{device}}"), ("Location", "{{location}}")], "Change")
         + button("Secure my account", "{{reset_url}}") + note("If you did not make this change, reset your password now and write to " + SUPPORT + ".", "bad"), WHY_ACC),
    mail("new-sign-in", "Account", "New sign-in alert", "support",
         "New sign-in to your OMGGamer account", "Check that this was you.",
         "Security alert", "warn", "New sign-in to your account",
         p("Your account was just signed in to from a device we have not seen before.")
         + facts([("When", "{{event_date}}"), ("Device", "{{device}}"), ("Location", "{{location}}"), ("IP address", "{{ip_address}}")], "Sign-in")
         + button("It was not me", "{{reset_url}}") + p("If it was you, there is nothing to do.", 13, MUTED, 0, 14, "center"), WHY_ACC),
    mail("account-deleted", "Account", "Account deletion confirmed", "support",
         "Your OMGGamer account has been deleted", "Confirmation of your deletion request.",
         "Account deleted", "info", "Your account is deleted",
         p("As you asked, your account has been deleted. You can no longer sign in or view keys in it.")
         + facts([("Account", "{{account_email}}"), ("Deleted on", "{{event_date}}")], "Request")
         + note("Records we must keep by law, such as invoices, are kept only for as long as the law requires."), WHY_ACC),
    # ---------------------------------------------------------------- PRO
    mail("pro-started", "OMG PRO", "PRO membership started", "orders",
         "Welcome to OMG PRO", "Your membership is active.",
         "PRO active", "ok", "You are now OMG PRO",
         p("Your membership is active and PRO prices apply while you are signed in.")
         + facts([("Plan", "{{pro_plan}}"), ("Paid today", "{{pro_price_today}}"), ("Then", "{{pro_price_recurring}} per month"), ("Next payment", "{{next_payment_date}}")], "Membership")
         + button("Manage membership", ACC)
         + note("PRO renews every month until you cancel, which you can do in your account. " + a("PRO terms", SITE + "/pro-terms/", LINK)), WHY_PRO),
    mail("pro-renewal", "OMG PRO", "PRO renewal receipt", "orders",
         "OMG PRO renewed: receipt {{invoice_number}}", "Your monthly membership payment.",
         "Renewed", "ok", "Your PRO membership renewed",
         p("Here is your receipt for this month.")
         + facts([("Receipt", "{{invoice_number}}"), ("Amount", "{{pro_price_recurring}}"), ("Paid with", "{{payment_method}}"), ("Period", "{{period}}"), ("Next payment", "{{next_payment_date}}")], "Receipt")
         + button("Manage membership", ACC), WHY_PRO),
    mail("pro-payment-failed", "OMG PRO", "PRO payment failed", "orders",
         "We could not renew your OMG PRO", "Update your payment method to keep PRO.",
         "Payment failed", "bad", "Your PRO payment did not go through",
         p("We could not take this month's payment. Update your payment method to keep your PRO prices.")
         + facts([("Amount", "{{pro_price_recurring}}"), ("Payment method", "{{payment_method}}"), ("Next try", "{{retry_date}}")], "Payment")
         + button("Update payment method", ACC), WHY_PRO),
    mail("pro-cancelled", "OMG PRO", "PRO cancelled", "orders",
         "Your OMG PRO cancellation", "Confirmation that PRO will not renew.",
         "Cancelled", "info", "Your PRO membership is cancelled",
         p("You will not be charged again.") + facts([("Cancelled on", "{{event_date}}"), ("Benefits until", "{{pro_end_date}}")], "Membership")
         + button("Rejoin PRO", ACC), WHY_PRO),
    # ---------------------------------------------------------------- support
    mail("support-received", "Support", "Support request received", "support",
         "We got your message: {{ticket_number}}", "Our team will reply by email.",
         "Request received", "info", "We have your message",
         p("Thanks for writing to us. Our team will reply to this email address.")
         + facts([("Ticket", "{{ticket_number}}"), ("Subject", "{{ticket_subject}}"), ("Sent", "{{event_date}}")], "Your request")
         + panel(title("Your message") + p("{{ticket_message}}", 14, BODY, 0, 0))
         + note("To add details, just reply to this email."), WHY_ACC),
    mail("support-reply", "Support", "Support reply", "support",
         "Reply to {{ticket_number}}: {{ticket_subject}}", "Our team has answered.",
         "New reply", "ok", "We replied to your request",
         panel(title("{{agent_name}} &middot; OMGGamer support") + p("{{reply_message}}", 14, BODY, 0, 0))
         + button("View conversation", "{{ticket_url}}"), WHY_ACC),
]

SAMPLE = {
    "customer_name": "Alex", "order_number": "10482", "order_date": "5 December 2026, 18:42", "payment_method": "Visa ending 4242",
    "billing_email": "alex@example.com", "account_email": "alex@example.com", "item_name": "Red Dead Redemption 2 (Global) (Xbox One) - Xbox Live - Digital Key",
    "item_platform": "Xbox One", "item_region": "Global", "item_type": "Digital key", "item_qty": "1", "item_total": "$30.00",
    "subtotal": "$30.00", "discount": "$3.00", "service_fee": "$1.20", "wallet_used": "$0.00", "total": "$28.20",
    "failure_reason": "Your bank declined the payment", "cancel_reason": "Payment was not completed in time", "event_date": "5 December 2026, 19:10",
    "money_status": "No payment was taken", "refund_amount": "$28.20", "refund_type": "Full refund", "refund_method": "Visa ending 4242",
    "refund_reference": "RF-10482-1", "refund_reason": "Item could not be supplied", "ticket_number": "OMG-2291", "ticket_status": "Resolved",
    "resolution": "Replacement key issued", "resolution_message": "We checked the key you reported and issued a replacement. It is in your account now.",
    "full_price": "$30.00", "deposit": "$3.00", "balance": "$27.00", "pay_by_date": "12 December 2026", "wallet_reason": "Balance not paid within 7 days",
    "wallet_balance": "$3.00", "gift_value": "$10.00", "gift_expiry": "5 December 2027", "expiry_time": "30 minutes", "otp_code": "482 913",
    "device": "Chrome on macOS", "location": "Dehradun, India (approximate)", "ip_address": "203.0.113.24", "pro_plan": "OMG PRO monthly",
    "pro_price_today": "$1.41", "pro_price_recurring": "$9.99", "next_payment_date": "5 January 2027", "invoice_number": "PRO-00817",
    "period": "5 Dec 2026 to 4 Jan 2027", "retry_date": "8 December 2026", "pro_end_date": "4 January 2027", "ticket_subject": "Question about activation",
    "ticket_message": "Can I redeem this key on an account registered in India?", "agent_name": "Sam", "reply_message": "Yes. This key is Global, so it can be redeemed on an account registered in India.",
    "year": "2026", "activation_guide_url": SITE, "retry_url": SITE + "/checkout/", "pay_url": SITE + "/account/orders/",
    "set_password_url": SITE + "/account/?set=sample", "verify_url": SITE + "/account/?verify=sample", "reset_url": SITE + "/account/?reset=sample", "ticket_url": SITE + "/contact/",
}


def data_uri(path):
    return "data:image/png;base64," + base64.b64encode(path.read_bytes()).decode()


def fill(text, values):
    return re.sub(r"\{\{(\w+)\}\}", lambda m: values.get(m.group(1), m.group(0)), text)


def main():
    out = ROOT.parent / "mu-plugins" / "omg-emails"
    out.mkdir(exist_ok=True)
    cover = "data:image/svg+xml," + "%3Csvg xmlns='http://www.w3.org/2000/svg' width='64' height='84'%3E%3Cdefs%3E%3ClinearGradient id='g' x1='0' y1='0' x2='1' y2='1'%3E%3Cstop stop-color='%237c3aed'/%3E%3Cstop offset='1' stop-color='%23e0115f'/%3E%3C/linearGradient%3E%3C/defs%3E%3Crect width='64' height='84' fill='url(%23g)'/%3E%3C/svg%3E"
    values = {**SAMPLE, "logo_url": data_uri(ROOT / "assets" / "logo-original.png"), "item_image": cover}
    previews = []
    for m in MAILS:
        doc = layout(m)
        (out / f"{m['id']}.html").write_text(doc)
        missing = set(re.findall(r"\{\{(\w+)\}\}", doc + m["subject"] + m["preheader"])) - set(values)
        assert not missing, (m["id"], missing)
        previews.append({"id": m["id"], "group": m["group"], "name": m["name"],
                         "from": ORDERS if m["from"] == "orders" else SUPPORT,
                         "subject": fill(m["subject"], values), "preheader": fill(m["preheader"], values),
                         "html": fill(doc, values)})
    subjects = [{k: m[k] for k in ("id", "name", "from", "subject", "preheader")} for m in MAILS]
    meta = {"mails": {m["id"]: m for m in subjects}, "row": rows([("__K__", "__V__")]), "total_row": rows([("__K__", "__V__")], True)}
    (out / "meta.json").write_text(json.dumps(meta, indent=2))
    (ROOT / "preview.html").write_text(PREVIEW.replace("__DATA__", json.dumps(previews).replace("</", "<\\/")))
    print(len(MAILS), "emails written")


PREVIEW = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>OMGGamer email designs</title>
<style>
*{box-sizing:border-box}body{margin:0;display:grid;grid-template-columns:290px minmax(0,1fr);height:100vh;background:#eceaf4;color:#140c26;font:14px/1.5 Poppins,system-ui,sans-serif}
nav{overflow:auto;border-right:1px solid #ddd8ea;padding:16px 12px;background:#fff}nav h1{font-size:16px;margin:0 0 4px}nav p{margin:0 0 12px;color:#645d7e;font-size:12px}
nav h2{font-size:11px;letter-spacing:.09em;text-transform:uppercase;color:#645d7e;margin:16px 6px 6px}
nav button{display:block;width:100%;text-align:left;background:none;border:0;border-radius:10px;color:#3d3556;padding:8px 10px;font:inherit;cursor:pointer;min-height:36px}
nav button:hover{background:#f3f0fb}nav button[aria-current=true]{background:#7c3aed;color:#fff}
main{display:flex;flex-direction:column;min-width:0}header{padding:12px 18px;border-bottom:1px solid #ddd8ea;background:#fff;display:flex;gap:16px;flex-wrap:wrap;align-items:center;justify-content:space-between}
#meta{min-width:0}#meta b{display:block;font-size:15px}#meta span{color:#645d7e;font-size:12px;display:block}
.sw button{background:#fff;border:1px solid #cfc8e2;color:#3d3556;border-radius:999px;padding:8px 16px;font:inherit;cursor:pointer}.sw button.on{background:#7c3aed;border-color:#7c3aed;color:#fff}
#stage{flex:1;overflow:auto;display:flex;justify-content:center;padding:16px}iframe{border:1px solid #ddd8ea;border-radius:14px;background:#ffffff;width:100%;max-width:720px;height:100%;min-height:600px}
iframe.phone{max-width:390px}
@media (max-width:800px){body{grid-template-columns:1fr;grid-template-rows:240px minmax(0,1fr)}nav{border-right:0;border-bottom:1px solid #ddd8ea}}
</style></head><body>
<nav aria-label="Emails"><h1>OMGGamer emails</h1><p>Design preview with sample data. Nothing is sent.</p><div id="list"></div></nav>
<main><header><div id="meta"></div><div class="sw"><button id="d" class="on">Desktop</button> <button id="m">Phone</button></div></header>
<div id="stage"><iframe id="view" title="Email preview" sandbox></iframe></div></main>
<script>
const E=__DATA__,list=document.getElementById('list'),view=document.getElementById('view');let group='';
function show(i){const e=E[i];view.srcdoc=e.html;const meta=document.getElementById('meta');meta.textContent='';
 [['b',e.subject],['span','From: OMGGamer <'+e.from+'>'],['span','Preview text: '+e.preheader]].forEach(([t,x])=>{const n=document.createElement(t);n.textContent=x;meta.appendChild(n)});
 list.querySelectorAll('button').forEach((b,k)=>b.setAttribute('aria-current',k===i));history.replaceState(null,'','#'+e.id)}
E.forEach((e,i)=>{if(e.group!==group){group=e.group;const h=document.createElement('h2');h.textContent=group;list.appendChild(h)}const b=document.createElement('button');b.textContent=e.name;b.onclick=()=>show(i);list.appendChild(b)});
for(const [id,phone] of [['d',false],['m',true]])document.getElementById(id).onclick=()=>{view.classList.toggle('phone',phone);document.getElementById('d').classList.toggle('on',!phone);document.getElementById('m').classList.toggle('on',phone)};
show(Math.max(0,E.findIndex(e=>'#'+e.id===location.hash)));
</script></body></html>
"""

if __name__ == "__main__":
    main()
