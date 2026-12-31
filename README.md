# Polyester Testnet Bot

Bot otomatis untuk **Polyester Testnet** (`api.testnet.polyester.com`) — aset paper/testnet tanpa nilai uang:

1. **Claim faucet harian** — otomatis tiap hari jam 09:00 WIB (`claim.py`)
2. **Trade volume** — maker round trip (beli di best bid → jual di best ask) untuk volume 30 hari / tier VIP (`trade.py`)

> Testnet only. Bukan nasihat keuangan; campaign bisa berubah kapan saja.

## Setup (sekali, manual di web)

1. Buat akun di https://testnet.polyester.com (login wallet disarankan).
2. **Link X atau Discord** di halaman akun (wajib untuk claim).
3. **Enroll MFA** (wajib untuk membuat API key).
4. Buka **API Keys** → buat key untuk **Main Account** → **Generate in browser**.
5. Set permission lalu **Save Changes**:
   - Tab **FUNDING → Main Account Data**: `Daily Reward Status` = Read, `Claim Daily Reward` = Write
   - Tab **SPOT TRADING**: `Balances` read + `Orders` write
6. Simpan kredensial ke file (jangan commit, jangan tempel di chat):

```bash
mkdir -p ~/.polyester && chmod 700 ~/.polyester
cat > ~/.polyester/api-key.json <<'JSON'
{"key_id": "ak_xxxxxxxxxxxxxxxx", "private_key": "TEMPEL_64_HEX_TANPA_0x"}
JSON
chmod 600 ~/.polyester/api-key.json
```

## Install & jalan

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt

python claim.py --status   # cek kesiapan (nol side effect)
python claim.py            # claim faucet kalau tersedia
python trade.py            # satu sesi trading (default max 30 menit / 20 trip)
```

Setting trade lewat env (`TRADE_SYMBOL`, `TRIP_PCT`, `TRIP_CAP_USD`, `TRIP_MIN_USD`,
`MAX_TRIPS`, `MAX_MINUTES`, `FILL_TIMEOUT`, `GUARD_PCT`, `CASH_FLOOR`) — lihat
docstring di `trade.py`.

## Otomatisasi

Cron/agent menjalankan:

- `claim.py` setiap hari jam 09:00 WIB (= 01:00 UTC / 02:00 UTC saat DST tidak berlaku di WIB, WIB = UTC+7 konstan)
- `trade.py` setelah claim berhasil

## Keamanan

- Private key **hanya** dipakai lokal untuk menandatangani request; tidak pernah dikirim ke mana pun.
- Jangan commit `api-key.json` / `.env` (sudah di `.gitignore`).
- Kalau key bocor: hapus di halaman API Keys, buat yang baru.

## Kredit

Logika signing & claim mengikuti pola `zannyzette/polyester-testnet-kit` (MIT) dan
dokumentasi resmi Polyester.
