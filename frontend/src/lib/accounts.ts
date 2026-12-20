/** Saved trading accounts (Angel One), as the server describes them. Secrets are never sent to the browser: only masked values and "saved" flags. */
export interface Account {
  id: string;
  broker?: "angelone";
  label: string;
  source: "saved" | "env";
  ucc: string;
  mobile: string;
  token: string;
  has_mpin: boolean;
  has_totp_secret: boolean;
  static_ip: string;
  default: boolean;
  connected: boolean;
  editable: boolean;
}
export interface AccountsResp {
  ok: boolean;
  mode: "sample" | "paper" | "live";
  can_connect: boolean;
  connected: boolean;
  active: string | null;
  default: string;
  readable: boolean;
  problem: string;
  accounts: Account[];
}
export interface AccountForm {
  broker?: "angelone";
  label: string;
  // Angel One fields
  api_key: string;
  client_code: string;
  pin: string;
  // Common fields
  totp_secret: string;
  clear_totp_secret: boolean;
  static_ip: string;
}
export const emptyForm = (): AccountForm => ({
  broker: "angelone",
  label: "",
  api_key: "",
  client_code: "",
  pin: "",
  totp_secret: "",
  clear_totp_secret: false,
  static_ip: "",
});
