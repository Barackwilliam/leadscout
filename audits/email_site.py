"""A business whose email is at its own domain (info@zenjihotel.com) most
likely has a website there, even when the map listing names none.

William, Dec 27: "Rekebisha" - drafts were telling businesses such as Holiday
Inn that they have no website because Overture listed none. A lead like that
now has https://<domain> checked first; if nothing opens there, it is treated
as having no website, as before.
"""

FREE_MAIL = {
    "gmail.com", "googlemail.com", "yahoo.com", "yahoo.co.uk", "yahoo.co.tz", "ymail.com",
    "rocketmail.com", "hotmail.com", "hotmail.co.uk", "outlook.com", "live.com", "msn.com",
    "icloud.com", "me.com", "mac.com", "aol.com", "protonmail.com", "proton.me", "pm.me",
    "gmx.com", "gmx.net", "mail.com", "yandex.com", "yandex.ru", "zoho.com", "zohomail.com",
    "inbox.com", "rediffmail.com", "mail.ru", "qq.com", "163.com", "tutanota.com",
    "hey.com", "fastmail.com", "africaonline.co.tz", "raha.com", "cats-net.com",
    "ttcl.co.tz", "habari.co.tz", "kicheko.com", "bol.co.tz", "costech.or.tz",
    "example.com", "email.com",
}


def domain_of(email: str) -> str:
    email = (email or "").strip().lower()
    if email.count("@") != 1:
        return ""
    domain = email.split("@", 1)[1].strip(". ")
    if "." not in domain or " " in domain or len(domain) > 253:
        return ""
    return domain


def site_from_email(email: str) -> str:
    """https://<domain> for an email at the business's own domain, else ''."""
    domain = domain_of(email)
    if not domain or domain in FREE_MAIL:
        return ""
    if any(domain.endswith("." + free) for free in FREE_MAIL):
        return ""
    return f"https://{domain}/"
