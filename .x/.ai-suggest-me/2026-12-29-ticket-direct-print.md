# Till ticket: one-tap printing without the print dialog

What: print the 80 mm ticket straight to the POS printer (ESC/POS) without the browser's print dialog, on the shop PC (USB) and on a phone (Bluetooth).
Why: the cashier now taps Ticket -> Print -> picks the printer. One tap would be faster at a busy till.
How: a small local bridge (e.g. a tiny service on the shop PC, or RawBT's intent/URL scheme on Android) that receives the ticket as text/ESC-POS; or WebUSB / Web Bluetooth (Chrome only, needs https and per-device permission).
Effort: 1-2 days, plus testing on the real printer model. Only if the dialog flow turns out too slow.
