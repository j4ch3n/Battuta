# Gateways

A gateway is a shared Worker that owns one integration. An app reaches it through a
binding that `battuta-artifact` generates for the app. Do not write gateway bindings
yourself.

| Gateway | Binding     | Use                                    | Reference                 |
| ------- | ----------- | -------------------------------------- | ------------------------- |
| `gdrive`| `env.GDRIVE`| Large file upload and download         | [gdrive](gdrive.md)       |
| `auth`  | `env.AUTH`  | Google sign-in, public apps only       | [sign-in](sign-in.md)     |

## Trust

Connected gateways are trusted, already-released dependencies. Use each one as its
reference describes. Do not test a gateway's functionality, access control or behaviour
when you build an app; check only the artifact's own code and how it calls the gateway.

## Private apps need no gateway for sign-in

A private app or private page is already protected by Cloudflare Access, which is set
up automatically. Do not wire `auth` or any other gateway to add sign-in to a private
app. The `auth` gateway is only for public apps where visitors must sign in.
