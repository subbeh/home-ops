"""The default Profile's aliexpress-coins cron job (docs/services/hermes/profiles.md#cron-jobs).

Prints the daily reminder, and Hermes pushes that to the app. It runs with --no-agent, so it makes no
model call. The AliExpress Android app opens links to m.aliexpress.com itself.
"""

print("Collect today's AliExpress coins: https://m.aliexpress.com/p/coin-index/index.html")
