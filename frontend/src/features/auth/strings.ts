/** Extra auth strings beyond src/locales/base.ts (merged additively by lib/i18n). */

const en = {
  rememberMe: "Remember me",
  backToLogin: "Back to sign in",
  goToLogin: "Already have an account? Sign in",
  goToRegister: "Don't have an account? Sign up",
  noTokenPrompt: "Open the link from your email to continue.",
  newPassword: "New password",
  confirmNewPassword: "Confirm new password",
  passwordMismatch: "Passwords do not match",
  consentRequired: "Please accept both agreements to continue.",
  backToCode: "Use authenticator app",
  orContinueWith: "Or continue with",
  socialSigningIn: "Signing you in…",
};

const zhHans = {
  rememberMe: "记住我",
  backToLogin: "返回登录",
  goToLogin: "已有账户？直接登录",
  goToRegister: "还没有账户？立即注册",
  noTokenPrompt: "请打开邮件中的链接以继续。",
  newPassword: "新密码",
  confirmNewPassword: "确认新密码",
  passwordMismatch: "两次输入的密码不一致",
  consentRequired: "请先同意两项条款后继续。",
  backToCode: "使用验证器应用",
  orContinueWith: "或使用以下方式登录",
  socialSigningIn: "正在登录…",
};

const es = {
  rememberMe: "Recuérdame",
  backToLogin: "Volver a iniciar sesión",
  goToLogin: "¿Ya tienes cuenta? Inicia sesión",
  goToRegister: "¿No tienes cuenta? Regístrate",
  noTokenPrompt: "Abre el enlace de tu correo para continuar.",
  newPassword: "Nueva contraseña",
  confirmNewPassword: "Confirma la nueva contraseña",
  passwordMismatch: "Las contraseñas no coinciden",
  consentRequired: "Acepta ambos acuerdos para continuar.",
  backToCode: "Usar app de autenticación",
  orContinueWith: "O continúa con",
  socialSigningIn: "Iniciando sesión…",
};

const fr = {
  rememberMe: "Se souvenir de moi",
  backToLogin: "Retour à la connexion",
  goToLogin: "Vous avez déjà un compte ? Connectez-vous",
  goToRegister: "Pas de compte ? Inscrivez-vous",
  noTokenPrompt: "Ouvrez le lien reçu par e-mail pour continuer.",
  newPassword: "Nouveau mot de passe",
  confirmNewPassword: "Confirmer le mot de passe",
  passwordMismatch: "Les mots de passe ne correspondent pas",
  consentRequired: "Veuillez accepter les deux conditions pour continuer.",
  backToCode: "Utiliser l'app d'authentification",
};

const de = {
  rememberMe: "Angemeldet bleiben",
  backToLogin: "Zurück zur Anmeldung",
  goToLogin: "Schon ein Konto? Anmelden",
  goToRegister: "Noch kein Konto? Registrieren",
  noTokenPrompt: "Öffne den Link aus deiner E-Mail, um fortzufahren.",
  newPassword: "Neues Passwort",
  confirmNewPassword: "Neues Passwort bestätigen",
  passwordMismatch: "Passwörter stimmen nicht überein",
  consentRequired: "Bitte beiden Zustimmungen akzeptieren, um fortzufahren.",
  backToCode: "Authenticator-App verwenden",
};

const ja = {
  rememberMe: "ログイン状態を保持",
  backToLogin: "ログインに戻る",
  goToLogin: "アカウントをお持ちですか？ログイン",
  goToRegister: "アカウントをお持ちでない？登録",
  noTokenPrompt: "続行するにはメールのリンクを開いてください。",
  newPassword: "新しいパスワード",
  confirmNewPassword: "新しいパスワード（確認）",
  passwordMismatch: "パスワードが一致しません",
  consentRequired: "続行するには両方の規約に同意してください。",
  backToCode: "認証アプリを使用",
};

export const strings = { en, "zh-hans": zhHans, es, fr, de, ja };
