import re
from typing import Optional
from urllib.parse import urlparse


def extract_domain(url_or_email: str) -> Optional[str]:
    """
    Extract the host name from a URL string or email address ("www." is removed, other
    subdomains are kept; use get_base_domain() to drop them).
    Example: 'https://careers.google.com/jobs' -> 'careers.google.com'
    Example: 'recruiter@microsoft.com' -> 'microsoft.com'
    """
    if not url_or_email:
        return None

    value = url_or_email.strip().lower()

    # If email address
    if "@" in value and not value.startswith("http://") and not value.startswith("https://"):
        parts = value.split("@")
        if len(parts) == 2:
            return parts[1].strip()

    # If URL
    if not value.startswith("http://") and not value.startswith("https://"):
        value = "https://" + value

    try:
        parsed = urlparse(value)
        hostname = parsed.netloc or parsed.path
        if ":" in hostname:
            hostname = hostname.split(":")[0]

        # Strip www.
        if hostname.startswith("www."):
            hostname = hostname[4:]

        return hostname if hostname else None
    except Exception:
        return None


# Second-level "public suffixes": for these the registrable domain has THREE parts
# (example.co.in, not co.in). This is a short hand-written list of the common ones, not the
# full Public Suffix List. For complete coverage replace get_base_domain with `tldextract`.
MULTI_PART_SUFFIXES = {
    # India
    "co.in", "net.in", "org.in", "ac.in", "edu.in", "gov.in", "res.in", "firm.in", "gen.in", "ind.in", "nic.in",
    # UK
    "co.uk", "org.uk", "ac.uk", "gov.uk", "ltd.uk", "plc.uk", "me.uk", "net.uk",
    # Australia / New Zealand
    "com.au", "net.au", "org.au", "edu.au", "gov.au", "co.nz", "org.nz", "net.nz", "ac.nz", "govt.nz",
    # Asia-Pacific and Middle East
    "co.jp", "or.jp", "ne.jp", "ac.jp", "com.cn", "net.cn", "org.cn", "gov.cn", "com.hk", "com.tw",
    "com.sg", "edu.sg", "com.my", "com.ph", "co.id", "or.id", "co.th", "in.th", "com.vn", "co.kr", "or.kr",
    "com.pk", "com.bd", "com.np", "com.lk", "co.il", "com.sa", "com.tr", "co.ae",
    # Africa
    "co.za", "org.za", "co.ke", "co.tz", "co.ug", "com.ng", "com.eg", "com.gh",
    # Americas
    "com.br", "net.br", "org.br", "com.mx", "com.ar", "com.co", "com.pe", "com.ve", "com.uy",
}


def get_base_domain(domain: str) -> Optional[str]:
    """
    Registrable ("base") domain: the part a company actually owns.
    'careers.google.com' -> 'google.com'     'mail.example.co.uk' -> 'example.co.uk'
    'hr.tcs.co.in' -> 'tcs.co.in'            'infosys.co.in' -> 'infosys.co.in'
    """
    if not domain:
        return None
    domain = domain.lower().strip().rstrip(".")
    parts = domain.split(".")
    if len(parts) <= 2:
        return domain
    if ".".join(parts[-2:]) in MULTI_PART_SUFFIXES:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])
