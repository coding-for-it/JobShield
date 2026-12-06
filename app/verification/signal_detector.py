from typing import List, Dict, Any


class SignalDetector:
    @classmethod
    def create_signal(
        cls,
        signal_type: str,
        severity: str,
        title: str,
        description: str,
        evidence: str,
        score_impact: int
    ) -> Dict[str, Any]:
        return {
            "signal_type": signal_type,
            "severity": severity,  # 'LOW', 'MEDIUM', 'HIGH', 'CRITICAL'
            "title": title,
            "description": description,
            "evidence": evidence,
            "score_impact": score_impact
        }

    @classmethod
    def detect_email_signals(cls, email_analysis_result: Dict[str, Any]) -> List[Dict[str, Any]]:
        signals = []

        # 1. Personal Email Provider
        if email_analysis_result.get("is_free_email"):
            signals.append(cls.create_signal(
                signal_type="PERSONAL_EMAIL",
                severity="MEDIUM",
                title="Recruiter Uses Free/Personal Email Domain",
                description="The recruiter sent this offer from a free email provider (e.g. Gmail/Yahoo/Hotmail) rather than an official company domain.",
                evidence=f"Sender Email: {email_analysis_result.get('sender_email')}",
                score_impact=10
            ))

        # 2. Domain Mismatch
        if email_analysis_result.get("domain_mismatch"):
            signals.append(cls.create_signal(
                signal_type="DOMAIN_MISMATCH",
                severity="HIGH",
                title="Recruiter Email Domain Mismatches Company Website",
                description="The recruiter's email domain does not match the company's verified web domain.",
                evidence=f"Sender Domain: {email_analysis_result.get('sender_domain')} vs Company Domain: {email_analysis_result.get('company_domain')}",
                score_impact=15
            ))

        # 3. Payment Request & Specific Fees
        payments = email_analysis_result.get("detected_payments", [])
        if payments:
            for kw in payments:
                if "registration" in kw:
                    signals.append(cls.create_signal(
                        signal_type="REGISTRATION_FEE",
                        severity="CRITICAL",
                        title="Registration Fee Requested",
                        description="Legitimate employers never charge candidates registration fees for job applications.",
                        evidence=f"Detected trigger phrase: '{kw}'",
                        score_impact=25
                    ))
                elif "training" in kw:
                    signals.append(cls.create_signal(
                        signal_type="TRAINING_FEE",
                        severity="CRITICAL",
                        title="Mandatory Paid Training Fee Requested",
                        description="The recruiter requests upfront payment for mandatory training courses.",
                        evidence=f"Detected trigger phrase: '{kw}'",
                        score_impact=20
                    ))
                elif "deposit" in kw:
                    signals.append(cls.create_signal(
                        signal_type="SECURITY_DEPOSIT",
                        severity="CRITICAL",
                        title="Security / Equipment Deposit Requested",
                        description="The recruiter asks for a monetary deposit before sending equipment or commencing work.",
                        evidence=f"Detected trigger phrase: '{kw}'",
                        score_impact=20
                    ))
                else:
                    signals.append(cls.create_signal(
                        signal_type="PAYMENT_REQUEST",
                        severity="CRITICAL",
                        title="Upfront Payment Request Detected",
                        description="The offer mentions monetary payment, transfer, or fee before hiring.",
                        evidence=f"Detected trigger phrase: '{kw}'",
                        score_impact=30
                    ))

        # 4. Urgency
        urgency = email_analysis_result.get("detected_urgency", [])
        if urgency:
            signals.append(cls.create_signal(
                signal_type="URGENT_LANGUAGE",
                severity="MEDIUM",
                title="Suspicious Urgency / Pressure Tactics",
                description="The communication creates artificial time pressure to rush decision making.",
                evidence=f"Detected phrases: {', '.join(urgency)}",
                score_impact=10
            ))

        # 5. Selection without interview
        no_interview = email_analysis_result.get("detected_no_interview", [])
        if no_interview:
            signals.append(cls.create_signal(
                signal_type="NO_INTERVIEW_SELECTION",
                severity="HIGH",
                title="Immediate Job Offer Without Interview",
                description="The candidate was purportedly selected without undergoing standard interview procedures.",
                evidence=f"Detected phrases: {', '.join(no_interview)}",
                score_impact=10
            ))

        # 6. Suspicious Messaging Links
        links = email_analysis_result.get("detected_links", [])
        if links:
            signals.append(cls.create_signal(
                signal_type="SUSPICIOUS_URL",
                severity="HIGH",
                title="Recruitment Redirected to Unofficial Chat Apps",
                description="Communication is directed toward informal messaging channels (Telegram/WhatsApp).",
                evidence=f"Detected channels/patterns: {', '.join(links)}",
                score_impact=15
            ))

        return signals

    @classmethod
    def detect_job_signals(cls, job_analysis: Dict[str, Any]) -> List[Dict[str, Any]]:
        """Signals for a job-posting URL check (URL structure + the text found on the page)."""
        signals: List[Dict[str, Any]] = []

        if job_analysis.get("blocked"):
            signals.append(cls.create_signal(
                signal_type="SUSPICIOUS_URL",
                severity="HIGH",
                title="URL Points to a Private or Internal Address",
                description="A real job posting lives on the public internet. This address is private, local or "
                            "internal, so it was not opened.",
                evidence=job_analysis.get("error") or f"URL: {job_analysis.get('url')}",
                score_impact=20,
            ))
            return signals

        if not job_analysis.get("valid"):
            signals.append(cls.create_signal(
                signal_type="SUSPICIOUS_URL",
                severity="HIGH",
                title="Invalid or Malformed Job URL",
                description=job_analysis.get("error", "URL format is invalid"),
                evidence=f"Input URL: {job_analysis.get('url')}",
                score_impact=15,
            ))
            return signals

        url_info = job_analysis.get("url_analysis", {})
        if url_info.get("is_ip_address"):
            signals.append(cls.create_signal(
                signal_type="SUSPICIOUS_URL",
                severity="HIGH",
                title="URL Uses Raw IP Address Hostname",
                description="Legitimate company job portals use registered domain names, not raw IP addresses.",
                evidence=f"Hostname: {url_info.get('hostname')}",
                score_impact=20,
            ))
        if not url_info.get("is_https"):
            signals.append(cls.create_signal(
                signal_type="SUSPICIOUS_URL",
                severity="MEDIUM",
                title="Unencrypted HTTP Connection",
                description="Job posting URL does not enforce secure HTTPS protocol.",
                evidence=f"URL: {url_info.get('url')}",
                score_impact=10,
            ))
        if url_info.get("domain_mismatch"):
            signals.append(cls.create_signal(
                signal_type="DOMAIN_MISMATCH",
                severity="MEDIUM",
                title="Job URL Domain Differs From the Company's Known Domain",
                description="The posting is not on the company's own website or a well-known job platform. "
                            "That can be legitimate (an agency or a smaller job board), so confirm on the "
                            "company's official careers page.",
                evidence=f"Job URL domain: {url_info.get('base_domain')} vs known company domain: "
                         f"{url_info.get('expected_company_domain')}",
                score_impact=10,
            ))
        if url_info.get("found_keywords"):
            signals.append(cls.create_signal(
                signal_type="SUSPICIOUS_URL",
                severity="MEDIUM",
                title="Suspicious Words in the URL",
                description="The link contains wording typical of scam pages (fees, chat apps, quick money).",
                evidence=f"Found: {', '.join(url_info['found_keywords'])}",
                score_impact=10,
            ))
        if url_info.get("excessive_subdomains"):
            signals.append(cls.create_signal(
                signal_type="SUSPICIOUS_URL",
                severity="LOW",
                title="Unusually Many Subdomains",
                description="Scam links often hide the real domain behind long chains of subdomains.",
                evidence=f"Hostname: {url_info.get('hostname')}",
                score_impact=5,
            ))
        if url_info.get("is_excessive_length"):
            signals.append(cls.create_signal(
                signal_type="SUSPICIOUS_URL",
                severity="LOW",
                title="Unusually Long URL",
                description="Very long links can hide where they really lead. Many genuine job links are long "
                            "too, so this is a weak signal.",
                evidence=f"Length: {len(url_info.get('url') or '')} characters",
                score_impact=5,
            ))

        if job_analysis.get("detected_payments"):
            signals.append(cls.create_signal(
                signal_type="PAYMENT_REQUEST",
                severity="CRITICAL",
                title="Job Description Contains Payment/Fee Mentions",
                description="Job text references monetary payments or fees required from applicants.",
                evidence=f"Phrases: {', '.join(job_analysis['detected_payments'])}",
                score_impact=30,
            ))
        # urgency / "selected without interview" phrases found on the page (same rules as for emails)
        text_facts = {
            "detected_urgency": job_analysis.get("detected_urgency", []),
            "detected_no_interview": job_analysis.get("detected_no_interview", []),
        }
        signals.extend(cls.detect_email_signals(text_facts))
        return signals

    @classmethod
    def detect_company_signals(cls, company_analysis_result: Dict[str, Any]) -> List[Dict[str, Any]]:
        signals = []

        # 1. Unreachable website
        if not company_analysis_result.get("reachable"):
            signals.append(cls.create_signal(
                signal_type="UNREACHABLE_WEBSITE",
                severity="HIGH",
                title="Company Website Unreachable",
                description="The company website URL could not be accessed or timed out.",
                evidence=company_analysis_result.get("error") or f"HTTP status code: {company_analysis_result.get('status_code')}",
                score_impact=10
            ))
        else:
            # Website is reachable
            if not company_analysis_result.get("has_careers_page"):
                signals.append(cls.create_signal(
                    signal_type="MISSING_CAREERS_PAGE",
                    severity="LOW",
                    title="No Public Careers / Jobs Section Found",
                    description="The website lacks an easily identifiable careers or job listings page.",
                    evidence=f"Analyzed website: {company_analysis_result.get('website')}",
                    score_impact=5
                ))

            if company_analysis_result.get("has_https"):
                # Positive indicator - reduces risk score
                signals.append(cls.create_signal(
                    signal_type="VERIFIED_COMPANY_DOMAIN",
                    severity="LOW",
                    title="Company Site Uses Secure HTTPS Domain",
                    description="Company website is served over encrypted SSL/TLS protocol.",
                    evidence=f"Secure URL: {company_analysis_result.get('website')}",
                    score_impact=-10
                ))

        return signals
