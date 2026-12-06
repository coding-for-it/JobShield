from datetime import datetime
from pydantic import BaseModel, EmailStr, Field
from typing import Optional, List


class EmailVerificationRequest(BaseModel):
    sender_name: str = Field("HR Recruiter", examples=["HR Recruitment Team"])
    sender_email: EmailStr = Field(..., examples=["hr@example.com"])
    subject: str = Field(..., examples=["Congratulations! Job Selection Notice"])
    body: str = Field(..., examples=["You have been selected for the position of Data Analyst..."])
    company_name: str = Field(..., examples=["TechCorp Solutions"])
    company_website: Optional[str] = Field(None, examples=["https://techcorp.com"])


class JobVerificationRequest(BaseModel):
    job_url: str = Field(..., examples=["https://techcorp.com/careers/data-analyst"])
    company_name: Optional[str] = Field(None, examples=["TechCorp Solutions"])


class CompanyVerificationRequest(BaseModel):
    company_name: str = Field(..., examples=["TechCorp Solutions"])
    website: str = Field(..., examples=["https://techcorp.com"])


class SignalResponse(BaseModel):
    id: Optional[int] = None
    signal_type: str
    severity: str
    title: str
    description: Optional[str] = None
    evidence: Optional[str] = None
    score_impact: int


class VerificationResultResponse(BaseModel):
    id: int
    user_id: int
    company_id: Optional[int] = None
    job_id: Optional[int] = None
    verification_type: str
    risk_score: int
    risk_level: str
    verification_status: str
    summary: Optional[str] = None
    created_at: datetime
    signals: List[SignalResponse] = []
    recommended_actions: List[str] = []


class PostingVerificationRequest(BaseModel):
    """A job posting pasted by the user. The three yes/no answers use None = "I don't know":
    an unknown answer never counts against the posting."""
    title: str = Field(..., min_length=2, max_length=255, examples=["Data Entry Executive"])
    description: str = Field(..., min_length=10, max_length=60000,
                             examples=["Work from home. Pay a registration fee to start..."])
    requirements: Optional[str] = Field(None, max_length=60000)
    benefits: Optional[str] = Field(None, max_length=60000)
    company_name: Optional[str] = Field(None, max_length=150, examples=["TechCorp Solutions"])
    has_company_profile: Optional[bool] = Field(None, description="Does the posting describe the hiring company?")
    has_company_logo: Optional[bool] = Field(None, description="Is a company logo shown on the posting?")
    has_screening_questions: Optional[bool] = Field(None, description="Are applicants asked screening questions?")
