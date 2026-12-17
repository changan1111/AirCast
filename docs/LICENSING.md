# Licensing (offline, no cloud)

AirCast checks a **signed licence file** on the customer's own computer. There is no licence server and no internet is needed.

## The idea in one minute
* You create a key pair **once**. The **private key** stays with you (never ship it). The **public key** is built into the product and can only *check* licences.
* For each customer you sign a small **licence file**: customer name, expiry date, optional user limit, grace days, what happens at expiry, and optionally the installation (and computer) it is for.
* The customer pastes it into **Admin > Licence**. Renewing is pasting a new file: no reinstall, no restart, no data loss.
* Changing even one letter of the file makes the signature fail.

## Your own installations vs customer installations
**Your source tree stays unlicensed**: `backend/app/license_pubkey.txt` has no key, so every local, test and demo installation you make from it works with **no licence, ever**. Licensing is switched on only inside the **customer package**, because the build tool writes your production public key into the zip (not into your source).

| Installation | Public key inside | Needs a licence? |
|---|---|---|
| Your development tree and local installs | none | No |
| Customer package | your production public key | Yes, one file per customer (trial or paid) |
| Your own *production* site that you run for yourself | your production public key | Issue yourself a long licence (for example 5 years), bound to that install |

To **test the licence screens and blocking on your own machine**, use a separate *dev* key pair: run `keygen --dir ~/aircast-dev-keys`, paste its public key into your local `license_pubkey.txt` (do not commit it), and sign dev licences with the dev private key. A dev licence is rejected by every customer build, because customer builds carry the production key.

## Vendor: one-time setup
```
python tools/license_tool.py keygen                     # writes ~/aircast-licence-keys/aircast_licence_private.key  (back it up, keep it secret)
python tools/make_customer_package.py --pubkey <the public key line it printed> --out AirCast_customer.zip
```
The package builder refuses to run without a valid public key, leaves out the vendor tool, tests and private keys, and does not change your source tree.
If you lose the private key you can still run existing licences, but you cannot issue new ones: you would have to ship a new public key to everyone.

## Vendor: trial, purchase, renewal
1. The customer installs AirCast and opens **Admin > Licence**; they send you the **Install ID** (the Computer ID only if you want to bind to the computer).
2. **Trial:** `python tools/license_tool.py sign --key ~/aircast-licence-keys/aircast_licence_private.key --customer "Acme TV" --days 14 --kind trial --install-id <ID> --out acme-trial.aircast-licence`
3. **Purchase / renewal:** sign a new file with a later date (`--expires 2027-12-31 --kind paid --max-users 10 ...`) for the **same Install ID**. The customer pastes it over the old one.
4. Check any file: `python tools/license_tool.py show acme-trial.aircast-licence`

A trial is just a short licence. Because the expiry is inside the signed file, the customer cannot edit or extend it; a reinstall creates a new Install ID, which the old file will not match.

## What the customer sees
| State | When | What happens |
|---|---|---|
| valid | more than 30 days left | nothing |
| expiring | 30 days or less | yellow banner for everyone |
| grace | expired, within the grace days (default 14) | everything works, red banner |
| expired | past grace | *new* exports, pending/instant clips and publishing are refused with a clear message (if the licence says `restrict`; `warn` only shows the banner) |
| unlicensed | no licence installed | same as expired: nothing can be made until a licence is installed |
| invalid | bad signature, other installation/computer, issued in the future | same as expired |

**Never blocked:** signing in, browsing recordings, watching and downloading existing exports, administration, and installing a new licence. **Never deleted:** any data. Work already queued or running when a licence lapses is finished.
The **user limit** (optional) stops *creating or re-enabling* users beyond the limit; existing users are never removed.

## Protection and its limits
* Editing the file, signing with another key, or using a file made for another installation are all refused (tested).
* **Clock set back:** AirCast remembers the latest date it has seen and counts from that, so moving the clock back gives nothing.
* **Customer 1's file given to customer 2 (fresh install):** refused when the licence is bound to an Install ID (always bind paid licences). An unbound licence would work anywhere.
* **A whole installation copied (folder + database) to another PC:** the Install ID travels with the database, so a licence bound only to the Install ID still passes. Add `--hardware-id <Computer ID>` to bind to the computer too. Do not use the Computer ID inside Docker or on virtual machines that are cloned or moved (it can change); reissue the licence after major hardware changes.
* **Not tamper-proof:** someone who can edit the program files can remove the check. The signature protects the licence, not the code. Short renewal terms and your contract are the real control.
* Without a server you cannot switch a licence off *before* its expiry date. Choose terms accordingly.
