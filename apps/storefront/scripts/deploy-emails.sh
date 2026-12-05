#!/bin/sh
# Deploys the store emails. Usage: deploy-emails.sh <commit>   (run in the site folder)
set -e
R=https://raw.githubusercontent.com/eiderlivingcom/omggamer-os/$1/apps
D=$(mktemp -d)
P=wp-content/plugins/omggamer-catalogue-connector
echo "035c039484d5858ae19d0549ea40f87add065863a98ac25d5188578d4dd32024  $P/includes/class-preorders.php" | sha256sum -c --quiet || { echo "connector differs, stopping"; exit 1; }
echo "f5b447d8d3530301a9aafaac1f3190c85d304c36b6095ff6f5ea350b24604d85  $P/omggamer-catalogue-connector.php" | sha256sum -c --quiet || { echo "connector differs, stopping"; exit 1; }
get() { curl -fsSL "$R/$1" -o "$D/$2"; }
mkdir -p $D/t
get storefront/mu-plugins/omg-emails.php omg-emails.php
get storefront/mu-plugins/omg-emails/account-deleted.html t/account-deleted.html
get storefront/mu-plugins/omg-emails/gift-code.html t/gift-code.html
get storefront/mu-plugins/omg-emails/key-issue.html t/key-issue.html
get storefront/mu-plugins/omg-emails/meta.json t/meta.json
get storefront/mu-plugins/omg-emails/new-sign-in.html t/new-sign-in.html
get storefront/mu-plugins/omg-emails/order-cancelled.html t/order-cancelled.html
get storefront/mu-plugins/omg-emails/order-completed.html t/order-completed.html
get storefront/mu-plugins/omg-emails/order-confirmation.html t/order-confirmation.html
get storefront/mu-plugins/omg-emails/order-review.html t/order-review.html
get storefront/mu-plugins/omg-emails/password-changed.html t/password-changed.html
get storefront/mu-plugins/omg-emails/payment-failed.html t/payment-failed.html
get storefront/mu-plugins/omg-emails/preorder-confirmed.html t/preorder-confirmed.html
get storefront/mu-plugins/omg-emails/preorder-ready.html t/preorder-ready.html
get storefront/mu-plugins/omg-emails/preorder-wallet.html t/preorder-wallet.html
get storefront/mu-plugins/omg-emails/pro-cancelled.html t/pro-cancelled.html
get storefront/mu-plugins/omg-emails/pro-payment-failed.html t/pro-payment-failed.html
get storefront/mu-plugins/omg-emails/pro-renewal.html t/pro-renewal.html
get storefront/mu-plugins/omg-emails/pro-started.html t/pro-started.html
get storefront/mu-plugins/omg-emails/refund.html t/refund.html
get storefront/mu-plugins/omg-emails/reset-password.html t/reset-password.html
get storefront/mu-plugins/omg-emails/sign-in-code.html t/sign-in-code.html
get storefront/mu-plugins/omg-emails/support-received.html t/support-received.html
get storefront/mu-plugins/omg-emails/support-reply.html t/support-reply.html
get storefront/mu-plugins/omg-emails/verify-email.html t/verify-email.html
get storefront/mu-plugins/omg-emails/welcome.html t/welcome.html
get api/wp-connector/omggamer-catalogue-connector/includes/class-preorders.php class-preorders.php
get api/wp-connector/omggamer-catalogue-connector/omggamer-catalogue-connector.php connector.php
get storefront/emails/assets/logo-original.png email-logo.png
get storefront/scripts/emails-setup-2026-12-05.php setup.php
for f in $D/omg-emails.php $D/class-preorders.php $D/connector.php $D/setup.php; do php -l $f >/dev/null; done
mkdir -p wp-content/mu-plugins/omg-emails wp-content/uploads/omg-brand
cp $D/t/* wp-content/mu-plugins/omg-emails/; cp $D/email-logo.png wp-content/uploads/omg-brand/email-logo.png
cp $P/includes/class-preorders.php $D/class-preorders.bak; cp $D/class-preorders.php $P/includes/class-preorders.php; cp $D/connector.php $P/omggamer-catalogue-connector.php
cp $D/omg-emails.php wp-content/mu-plugins/omg-emails.php
chmod 755 wp-content/mu-plugins/omg-emails; chmod 644 wp-content/mu-plugins/omg-emails/* wp-content/mu-plugins/omg-emails.php wp-content/uploads/omg-brand/email-logo.png
echo files installed
wp eval-file $D/setup.php 2>&1 | tail -12
