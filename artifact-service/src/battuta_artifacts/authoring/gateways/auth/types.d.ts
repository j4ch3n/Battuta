// Contract for the Battuta auth gateway as seen from a public app Worker.
// The binding is assigned by battuta-artifact at deploy time; the app's identity is bound through the service props.

export interface AuthUser {
  id: string;
  name: string;
  email: string;
  image: string | null;
}

export interface AuthSession {
  user: AuthUser;
  session: { id: string; expiresAt: string };
}

export interface AuthUserSummary {
  id: string;
  name: string;
  image: string | null;
  status: "active" | "disabled";
}

export interface AuthGateway {
  // Better Auth's /api/auth/* routes for this app; the app's server route forwards requests here.
  fetch(request: Request): Promise<Response>;
  // The signed-in active user for the request's cookie or bearer header, or null.
  getSession(input: {
    cookie: string | null;
    authorization: string | null;
  }): Promise<AuthSession | null>;
  getUsersByIds(ids: string[]): Promise<AuthUserSummary[]>;
}
