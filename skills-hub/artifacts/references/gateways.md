# Gateways

A gateway is a shared Worker that owns one integration. An app reaches it through a
binding that `battuta-artifact` generates for the app. Do not write gateway bindings
yourself.

| Gateway | Binding     | Use                                    | Reference                 |
| ------- | ----------- | -------------------------------------- | ------------------------- |
| `gdrive`| `env.GDRIVE`| Large file upload and download         | [gdrive](gdrive.md)       |
| `auth`  | `env.AUTH`  | Google sign-in, public apps only       | [sign-in](sign-in.md)     |

## Trust

Shared gateway Workers, such as `gdrive-gateway`, are trusted, already-released
dependencies. When an artifact uses one, don't test the gateway's access control or
behaviour; check only the artifact's own code and how it calls the gateway.
