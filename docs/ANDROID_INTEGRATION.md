# Android Integration Guide (Oppo F21s Pro / Android Devices)

## Why a Separate Android Component Is Needed
Standard web browsers (Chrome/Safari) cannot access an Android phone's SMS inbox due to operating system sandboxing. Therefore, FinSync keeps the core platform 100% web-based and exposes a secure REST API for an optional Android companion.

## Google Play & Android Permission Rules
- **`READ_SMS` Policy:** Google Play strictly limits `READ_SMS` to default SMS handlers or pre-approved financial apps.
- **Recommended Approach (`NotificationListenerService`):** Listen only to bank/UPI notification alerts with explicit user opt-in, filter out OTPs and personal messages **on-device**, and transmit only structured JSON fields over HTTPS.
- **Never Upload Full Inbox:** FinSync does not accept or store bulk private SMS archives.

## Local Network Testing (MacBook + Oppo F21s Pro)
1. Ensure your MacBook Air M5 and Oppo F21s Pro are on the same Wi-Fi network.
2. Start FinSync (`python app.py` binds to `0.0.0.0:5001`).
3. Log into FinSync -> **Settings** -> **Generate New API Token**.
4. Send a structured transaction from Android (or curl) to `POST http://<MAC_IP>:5001/api/v1/sms-sync`:

```bash
curl -X POST http://127.0.0.1:5001/api/v1/sms-sync \
  -H "Authorization: Bearer YOUR_API_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "amount": 340.00,
    "transaction_type": "debit",
    "merchant": "Swiggy",
    "payment_method": "Google Pay",
    "masked_account": "XX1234",
    "transaction_reference": "UPI412398765432",
    "description": "Synced from Android"
  }'
```
