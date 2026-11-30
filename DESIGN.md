# SkipQ visual system

Use flat, operational layouts inspired by Indian tea shops and Darshini counters. Purple or violet gradients, glassmorphism, and nested cards are prohibited.

| Surface | Tokens and usage |
| --- | --- |
| Customer `/order` | Kulhad cream `#FAF6F0` background, roasted espresso `#1C1410` text, burnt terracotta `#C2410C` for the mic and primary checkout actions, cardamom green `#15803D` for PAID and READY only, amber `#D97706` for pending and low confidence |
| Cashier and Kitchen `/pos` | Dark slate `#111315` background, muted `#1A1D21` panels, 1px `#2A2F36` hairlines, large unmistakable token numbers, left-edge strips for amber pending cash, blue preparing, and green ready |
| Owner `/admin` | Warm neutral `#F7F5F2` canvas, flat white `#FFFFFF` data surfaces, sharp 1px `#E5E0D8` hairlines, espresso `#1C1410` text, and terracotta accents for primary actions |

Use Google Fonts Bricolage Grotesque for headings and display, DM Sans for body and controls, and JetBrains Mono with `font-variant-numeric: tabular-nums` for prices, timestamps, and token numbers. Use system fallback fonts if the network blocks a font request.

Keep Customer and POS controls at least 48×48 px with at least 8 px between interactive targets. Keep the Customer's primary action in the thumb zone, and label status changes in text so they remain legible in sunlight and without color or sound.

The mic waveform ring responds to live `AnalyserNode` samples only while recording. Keep the privacy notice immediately below the mic. The Customer token and POS 58 mm receipt use a perforated tear edge and an oversized monospace token number. Printer feedback stays local to the order being printed and preserves the receipt on screen.
