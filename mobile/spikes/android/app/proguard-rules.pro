# Phase 6B.1 spike: R8 rules, used only to measure the release size.
# Bouncy Castle's lightweight TLS API needs no reflection; these keep its warnings quiet
# about JDK-only classes (javax.naming, etc.) that Android doesn't ship.
-dontwarn javax.naming.**
-dontwarn org.bouncycastle.jsse.**
