# SiteVisit | Full-Stack / AI Intern assessment — Syed Owais

**Tools and why.** Telegram's Bot API and Python long polling avoid both a public webhook and a hosted server. SQLite stores the CRM and reply queue. FastAPI serves the read-only CRM on the laptop. Rules control lead stages and booking. Groq can phrase the property reply using the free tier, with normal text as a fallback. Telegram inline buttons carry specific slot choices; no external calendar is required.

**Stage rules.** The first enquiry creates one New lead keyed by Telegram chat ID. A substantive reply moves it to Engaged, stores the latest reply, and offers available demo slots. Tapping or typing an offered slot moves it to Booked and saves the time before sending the confirmation. A local parser captures explicitly stated property, area and budget in separate fields. Rescheduling keeps the existing slot until the replacement is saved; confirmed cancellation releases it. Ambiguous choices do not create bookings. Duplicate Telegram update IDs are ignored.

**500 simultaneous users.** The single poller and reply loop become bottlenecks; SQLite also serializes writes and Telegram has rate limits. For production, move shared state to Postgres, use a durable queue and multiple workers while preserving chat order, and add rate-limit and delivery monitoring.

**Cost.** Expected demo cost is ₹0 using a Telegram bot and existing laptop and internet. For this demo I use Groq only within its free-tier allowance; the bot still works without a key. Production costs depend on hosting and scale.

**Where I got stuck and what I tried.** [Use your real experience with Meta onboarding and the fallback. Include what you tried and whether the Telegram and Groq runs were successful. If Groq fell back, say so.]

**One change for a broker.** Offer slots based on an assigned agent's real calendar availability.

**Time spent.** [Replace with your actual hours spent on setup, learning, verification, and recording. Be accurate about any AI assistance.]

