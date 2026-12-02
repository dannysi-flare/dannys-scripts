# AS-3316 — CA children[]→address[] migration: prod overlap blockers

Users in **prod** (`data-collection.datapoints`, docoloco schema `66dec1950af2fa0007b0e36a`) who have BOTH old `children[]` address data AND new `address[]` data populated. This is the hard-blocker set: the migration must NOT blindly write `address[]` for these users.

- **Total both-populated:** 30
- **Real conflict** (old `children[]` history fields present): 15
- **Current-residence-only** (no history; likely safe): 15
- **Rich on BOTH sides** (history AND a non-trivial `address[]`): 9 → `69ebede267036d9ecb18bcd3`, `69e0a54d34759842a8b31d21`, `688a3b4ce41c710008a6003a`, `67e718684c12f40008f7f7b9`, `67851bb4fcf7d7000882bda7`, `690fd50ff18e0a83f100f96b`, `6935bf1333c9593b1c13e677`, `69d4430b5ab40e5f33211073`, `6998cc96b868446d62716078`

> Machine-readable full values: `blockers.json` (per user: `children_old`, `address_new`, classification).

## Per-user summary

| userId | class | children_old (history fields) | address_new fields |
|---|---|---|---|
| `68cefc81ac5c3a0008311998` | history | addyDate, history, oldAddy, oldAddyDate, oldAddyWho | childrenZip |
| `69ebede267036d9ecb18bcd3` | 🔴 rich-both | addyDate, oldAddy, oldAddyWhoUnmarried | addyDate, childrenZip |
| `69e9fe6aa13c070b62f85ef6` | current-only | — | addyDate, childrenAddressAptUnitEtc, childrenAddressCity, childrenAddressStreet, childrenCountry, childrenState, childrenZip |
| `69e0a54d34759842a8b31d21` | 🔴 rich-both | addyDate, history | childrenAddressStreet, childrenZip |
| `69ef8ba08328f7c7d19a59ad` | current-only | — | addyDate, childrenAddressCity, childrenAddressStreet, childrenCountry, childrenState, childrenZip |
| `69eb2a5936b2ae733c906049` | history | history | childrenZip |
| `697c4606e6af270a382de6bc` | current-only | — | childrenZip |
| `6a062c8cf32d044c72da1974` | current-only | — | addyDate, childrenAddressAptUnitEtc, childrenAddressCity, childrenAddressStreet, childrenCountry, childrenState, childrenZip |
| `688a3b4ce41c710008a6003a` | 🔴 rich-both | addyDate, history | addyDate, adultName, childrenState |
| `67e718684c12f40008f7f7b9` | 🔴 rich-both | history | adultName |
| `69dd4dd8f29d067438a23254` | history | addyDate, oldAddyWhoUnmarried | childrenZip |
| `67851bb4fcf7d7000882bda7` | 🔴 rich-both | addyDate, history, oldAddy, oldAddyDate, oldAddyWho | addyDate, adultName, childrenAddressCity, childrenAddressCounty, childrenAddressStreet, childrenCountry, childrenState, childrenZip, residenceOther |
| `69f24bd0fc634bc617ae1b6d` | current-only | — | childrenAddressCity, childrenAddressStreet, childrenCountry, childrenState, childrenZip |
| `690fd50ff18e0a83f100f96b` | 🔴 rich-both | history | adultName, childrenZip |
| `695542087f64c3a6023a56d0` | current-only | — | addyDate, adultName, childrenAddressAptUnitEtc, childrenAddressCity, childrenAddressCounty, childrenAddressStreet, childrenCountry, childrenState, childrenZip, residenceOther |
| `69ee5e26759847ca34b7c007` | history | addyDate, oldAddy, oldAddyWhoUnmarried | childrenZip |
| `6a04e1842cfedd59444d6d12` | current-only | — | addyDate, childrenAddressCity, childrenAddressStreet, childrenState, childrenZip |
| `69bc1261af676b2c059e2d6f` | history | addyDate, history, oldAddy, oldAddyDate, oldAddyWho | childrenZip |
| `67851dc0ec4d7200083295d4` | current-only | — | addyDate, childrenAddressCity, childrenAddressStreet, childrenCountry, childrenState, childrenZip |
| `694b46bdf316739dfee3d915` | current-only | — | addyDate, adultName, childrenAddressCity, childrenAddressCounty, childrenAddressStreet, childrenCountry, childrenState, childrenZip, residenceOther |
| `68c4ec12cd09b900079b0c69` | history | addyDate, history | childrenZip |
| `67e9396b97ef4e000855509d` | current-only | — | adultName, childrenAddressCity, childrenAddressCounty, childrenAddressStreet, childrenCountry, childrenState, childrenZip |
| `6935bf1333c9593b1c13e677` | 🔴 rich-both | addyDate, history, oldAddy, oldAddyDate, oldAddyWho | addyDate, adultName, childrenAddressCity, childrenAddressCounty, childrenAddressStreet, childrenCountry, childrenState, childrenZip, residenceOther |
| `69d4430b5ab40e5f33211073` | 🔴 rich-both | addyDate, history | adultName, childrenAddressCity, childrenAddressStreet, childrenCountry, childrenState, childrenZip, residenceOther |
| `69e72fe9713560d13e7f2a28` | current-only | — | addyDate, childrenAddressAptUnitEtc, childrenAddressCity, childrenAddressStreet, childrenCountry, childrenState, childrenZip |
| `69f155c57e50d3ec67bed144` | current-only | — | addyDate, childrenAddressCity, childrenAddressStreet, childrenState, childrenZip |
| `6a1bcd7d2936638945d717dd` | current-only | — | addyDate, childrenAddressCity, childrenAddressStreet, childrenCountry, childrenState, childrenZip |
| `6a007a55f188cb12a6dfb0cb` | current-only | — | addyDate, childrenAddressCity, childrenAddressStreet, childrenCountry, childrenState, childrenZip |
| `6a033e40ea388087763267bf` | current-only | — | childrenAddressCity, childrenAddressStreet, childrenCountry, childrenState, childrenZip |
| `6998cc96b868446d62716078` | 🔴 rich-both | history | addyDate, adultName, childrenAddressAptUnitEtc, childrenAddressCity, childrenAddressCounty, childrenAddressStreet, childrenCountry, childrenState, childrenZip, residenceOther |
