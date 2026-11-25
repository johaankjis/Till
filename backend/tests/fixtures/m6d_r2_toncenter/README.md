Genuine Toncenter testnet v3 response bodies (anonymous, no credentials), captured
2026-11-25 20:59-21:07Z for seller account 0:7D05A97CBC8662CF1C6AAA807515994794562E39D070C34547A53A8C4F9E18F1.
Second live payment TILL-T6VY9DN42UHQ: tx VL9Y50CjoaygpGT3mV+6pPgJWIQZW+AD37eg9hcrPn0= LT 112136878000001,
chain time 1795637056 (2026-11-25T20:04:16Z), predecessor = checkpoint LT 112006266000003
(iyiJDd+Pk7BXuk6yom8hnaiJgi4rwxCXBjcOXNSJ7qY=). Order expired 20:13:10Z.

- seller_desc_head_stale.json: GET transactions?account=A&limit=20&sort=desc (exact watcher query) -> omits the new tx
- seller_desc_endlt_new_head_stale.json: ...&sort=desc&end_lt=112136878000001 -> still omits it
- seller_asc_nostart_stale.json: ...&sort=asc (no start_lt) -> omits it
- seller_asc_from_checkpoint.json: ...&start_lt=112006266000003&limit=20&sort=asc -> [checkpoint, new tx] (start_lt inclusive)
- seller_asc_from_checkpoint_limit1.json: ...&start_lt=112006266000003&end_lt=112136878000001&limit=1&sort=asc -> [checkpoint]
- seller_asc_after_checkpoint.json: ...&start_lt=112006266000004&limit=10&sort=asc -> [new tx]
- seller_account_state.json: accountStates?address=A&include_boc=false -> last_transaction_lt 112136878000001
- seller_wallet_information.json: walletInformation?address=A&use_v2=false
- transactions_by_in_msg.json: transactionsByMessage?msg_hash=gn7rTAQEoeihvzFuJiqDdjbcomo43xAgFl34Ablo9/8=
- customer_desc.json: customer wallet listing (shows outgoing tx 112136873000043)
- rate_limited_429_body.json: body of an HTTP 429 response
Response headers deliberately not retained (they carried Cloudflare cookies).
