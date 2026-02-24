from fastapi import FastAPI, APIRouter, HTTPException, Depends, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from dotenv import load_dotenv
from starlette.middleware.cors import CORSMiddleware
from motor.motor_asyncio import AsyncIOMotorClient
import os
import logging
from pathlib import Path
from pydantic import BaseModel, Field, ConfigDict
from typing import List, Optional
import uuid
from datetime import datetime, timezone, timedelta
import jwt
from passlib.context import CryptContext
import random
from calendar import monthcalendar

ROOT_DIR = Path(__file__).parent

# ============== HELPER FUNCTIONS ==============

def get_nth_sunday(year: int, month: int, n: int) -> datetime:
    """Get the nth Sunday of a given month (n=1 for 1st, n=4 for 4th)"""
    cal = monthcalendar(year, month)
    sundays = [week[6] for week in cal if week[6] != 0]
    if n <= len(sundays):
        return datetime(year, month, sundays[n - 1])
    return datetime(year, month, sundays[-1])  # Return last Sunday if n exceeds

def get_3rd_sunday(year: int, month: int) -> datetime:
    """Get 3rd Sunday of the month for contribution due date"""
    return get_nth_sunday(year, month, 3)

def get_4th_sunday(year: int, month: int) -> datetime:
    """Get 4th Sunday of the month for EMI due date"""
    return get_nth_sunday(year, month, 4)
load_dotenv(ROOT_DIR / '.env')

# MongoDB connection
mongo_url = os.environ['MONGO_URL']
client = AsyncIOMotorClient(mongo_url)
db = client[os.environ['DB_NAME']]

# JWT Configuration
SECRET_KEY = os.environ.get('JWT_SECRET', 'shri-bhavani-secret-key-2024-fintech')
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_HOURS = 24

# Password hashing
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
security = HTTPBearer()

app = FastAPI(title="Shri Bhavani Self Help Group API")
api_router = APIRouter(prefix="/api")

# ============== MODELS ==============

class UserBase(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    phone: str
    name: str
    role: str = "member"  # admin or member
    is_active: bool = True
    joining_date: str = Field(default_factory=lambda: datetime.now(timezone.utc).strftime("%Y-%m-%d"))
    initial_capital: float = 0.0
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

class UserCreate(BaseModel):
    phone: str
    name: str
    password: str
    role: str = "member"
    initial_capital: float = 0.0

class UserLogin(BaseModel):
    phone: str
    password: str

class UserUpdate(BaseModel):
    name: Optional[str] = None
    phone: Optional[str] = None
    is_active: Optional[bool] = None
    initial_capital: Optional[float] = None
    total_capital: Optional[float] = None
    pending_loan: Optional[float] = None

class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: dict

class MemberResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str
    phone: str
    name: str
    role: str
    is_active: bool
    joining_date: str
    initial_capital: float
    total_capital: float = 0.0
    total_contributions: float = 0.0
    total_loans: float = 0.0
    pending_loan: float = 0.0
    total_penalties: float = 0.0
    created_at: str

class ContributionBase(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    member_id: str
    member_name: str
    amount: float = 1000.0
    month: str  # Format: YYYY-MM
    status: str = "pending"  # pending, paid, late
    paid_date: Optional[str] = None
    due_date: str
    penalty_amount: float = 0.0
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

class ContributionCreate(BaseModel):
    member_id: str
    month: str
    amount: float = 1000.0
    status: str = "pending"

class LoanBase(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    member_id: str
    member_name: str
    amount: float
    interest_rate: float = 1.0  # 1% monthly flat
    tenure_months: int = 10  # 10 or 20 months
    emi_amount: float = 0.0
    total_interest: float = 0.0
    total_amount: float = 0.0
    paid_amount: float = 0.0
    remaining_amount: float = 0.0
    paid_emis: int = 0
    pending_emis: int = 0
    status: str = "pending"  # pending, approved, rejected, active, closed
    approved_by: Optional[str] = None
    approved_date: Optional[str] = None
    disbursement_date: Optional[str] = None
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

class LoanCreate(BaseModel):
    member_id: str
    amount: float
    interest_rate: float = 1.0
    tenure_months: int = 10

class LoanApproval(BaseModel):
    status: str  # approved or rejected

class EMIBase(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    loan_id: str
    member_id: str
    member_name: str
    emi_number: int
    amount: float
    principal: float
    interest: float
    due_date: str
    status: str = "pending"  # pending, paid, overdue
    paid_date: Optional[str] = None
    penalty_amount: float = 0.0  # Penalty for late payment (₹100/day after 4th Sunday)
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

class EMIPayment(BaseModel):
    paid_date: Optional[str] = None

class TransactionBase(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    member_id: str
    member_name: str
    type: str  # contribution, loan_disbursement, emi_payment, penalty, interest
    amount: float
    description: str
    balance_after: float = 0.0
    status: str = "completed"
    reference_id: Optional[str] = None
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

class TicketBase(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    selected_member_id: str
    selected_member_name: str
    amount: float
    reason: str = "Random selection for fund utilization"
    created_by: str
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

class ReminderBase(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    type: str  # contribution, emi, penalty
    title: str
    message: str
    target_members: List[str] = []
    is_read: bool = False
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

# ============== AUTH HELPERS ==============

def create_access_token(data: dict):
    to_encode = data.copy()
    expire = datetime.now(timezone.utc) + timedelta(hours=ACCESS_TOKEN_EXPIRE_HOURS)
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)

def verify_password(plain_password, hashed_password):
    return pwd_context.verify(plain_password, hashed_password)

def get_password_hash(password):
    return pwd_context.hash(password)

async def get_current_user(credentials: HTTPAuthorizationCredentials = Depends(security)):
    try:
        payload = jwt.decode(credentials.credentials, SECRET_KEY, algorithms=[ALGORITHM])
        user_id = payload.get("sub")
        if user_id is None:
            raise HTTPException(status_code=401, detail="Invalid token")
        user = await db.users.find_one({"id": user_id}, {"_id": 0})
        if user is None:
            raise HTTPException(status_code=401, detail="User not found")
        return user
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Token expired")
    except jwt.PyJWTError:
        raise HTTPException(status_code=401, detail="Invalid token")

async def get_admin_user(current_user: dict = Depends(get_current_user)):
    if current_user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")
    return current_user

# ============== AUTH ROUTES ==============

@api_router.post("/auth/register", response_model=TokenResponse)
async def register(user_data: UserCreate):
    existing = await db.users.find_one({"phone": user_data.phone})
    if existing:
        raise HTTPException(status_code=400, detail="Phone number already registered")
    
    user = UserBase(
        phone=user_data.phone,
        name=user_data.name,
        role=user_data.role,
        initial_capital=user_data.initial_capital
    )
    user_dict = user.model_dump()
    user_dict["password_hash"] = get_password_hash(user_data.password)
    user_dict["total_capital"] = user_data.initial_capital
    user_dict["total_contributions"] = 0.0
    user_dict["total_loans"] = 0.0
    user_dict["pending_loan"] = 0.0
    user_dict["total_penalties"] = 0.0
    
    await db.users.insert_one(user_dict)
    
    token = create_access_token({"sub": user.id, "role": user.role})
    return TokenResponse(
        access_token=token,
        user={k: v for k, v in user_dict.items() if k != "password_hash" and k != "_id"}
    )

@api_router.post("/auth/login", response_model=TokenResponse)
async def login(login_data: UserLogin):
    user = await db.users.find_one({"phone": login_data.phone}, {"_id": 0})
    if not user:
        raise HTTPException(status_code=401, detail="Invalid credentials")
    if not verify_password(login_data.password, user.get("password_hash", "")):
        raise HTTPException(status_code=401, detail="Invalid credentials")
    if not user.get("is_active", True):
        raise HTTPException(status_code=403, detail="Account is deactivated")
    
    token = create_access_token({"sub": user["id"], "role": user["role"]})
    return TokenResponse(
        access_token=token,
        user={k: v for k, v in user.items() if k != "password_hash"}
    )

@api_router.get("/auth/me")
async def get_me(current_user: dict = Depends(get_current_user)):
    return {k: v for k, v in current_user.items() if k != "password_hash"}

# ============== MEMBER ROUTES ==============

@api_router.get("/members", response_model=List[MemberResponse])
async def get_members(current_user: dict = Depends(get_admin_user)):
    members = await db.users.find({"role": "member"}, {"_id": 0, "password_hash": 0}).to_list(1000)
    return members

@api_router.get("/members/{member_id}", response_model=MemberResponse)
async def get_member(member_id: str, current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "admin" and current_user["id"] != member_id:
        raise HTTPException(status_code=403, detail="Access denied")
    member = await db.users.find_one({"id": member_id}, {"_id": 0, "password_hash": 0})
    if not member:
        raise HTTPException(status_code=404, detail="Member not found")
    return member

@api_router.post("/members", response_model=MemberResponse)
async def create_member(user_data: UserCreate, current_user: dict = Depends(get_admin_user)):
    existing = await db.users.find_one({"phone": user_data.phone})
    if existing:
        raise HTTPException(status_code=400, detail="Phone number already exists")
    
    user = UserBase(
        phone=user_data.phone,
        name=user_data.name,
        role="member",
        initial_capital=user_data.initial_capital
    )
    user_dict = user.model_dump()
    user_dict["password_hash"] = get_password_hash(user_data.password)
    user_dict["total_capital"] = user_data.initial_capital
    user_dict["total_contributions"] = 0.0
    user_dict["total_loans"] = 0.0
    user_dict["pending_loan"] = 0.0
    user_dict["total_penalties"] = 0.0
    
    await db.users.insert_one(user_dict)
    
    # Create initial transaction
    if user_data.initial_capital > 0:
        tx = TransactionBase(
            member_id=user.id,
            member_name=user.name,
            type="contribution",
            amount=user_data.initial_capital,
            description="Initial capital contribution",
            balance_after=user_data.initial_capital
        )
        await db.transactions.insert_one(tx.model_dump())
    
    return {k: v for k, v in user_dict.items() if k != "password_hash" and k != "_id"}

@api_router.put("/members/{member_id}", response_model=MemberResponse)
async def update_member(member_id: str, update_data: UserUpdate, current_user: dict = Depends(get_admin_user)):
    member = await db.users.find_one({"id": member_id})
    if not member:
        raise HTTPException(status_code=404, detail="Member not found")
    
    update_dict = {k: v for k, v in update_data.model_dump().items() if v is not None}
    if update_dict:
        await db.users.update_one({"id": member_id}, {"$set": update_dict})
    
    updated = await db.users.find_one({"id": member_id}, {"_id": 0, "password_hash": 0})
    return updated

@api_router.delete("/members/{member_id}")
async def delete_member(member_id: str, current_user: dict = Depends(get_admin_user)):
    result = await db.users.delete_one({"id": member_id})
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Member not found")
    return {"message": "Member deleted successfully"}

# ============== CONTRIBUTION ROUTES ==============

@api_router.get("/contributions")
async def get_contributions(
    member_id: Optional[str] = None,
    month: Optional[str] = None,
    status: Optional[str] = None,
    current_user: dict = Depends(get_current_user)
):
    query = {}
    if current_user["role"] != "admin":
        query["member_id"] = current_user["id"]
    elif member_id:
        query["member_id"] = member_id
    if month:
        query["month"] = month
    if status:
        query["status"] = status
    
    contributions = await db.contributions.find(query, {"_id": 0}).sort("created_at", -1).to_list(1000)
    return contributions

@api_router.post("/contributions")
async def create_contribution(data: ContributionCreate, current_user: dict = Depends(get_admin_user)):
    member = await db.users.find_one({"id": data.member_id}, {"_id": 0})
    if not member:
        raise HTTPException(status_code=404, detail="Member not found")
    
    # Check if contribution already exists for this month
    existing = await db.contributions.find_one({
        "member_id": data.member_id,
        "month": data.month
    })
    if existing:
        raise HTTPException(status_code=400, detail="Contribution already exists for this month")
    
    # Calculate due date (3rd Sunday of the month)
    year, month_num = map(int, data.month.split("-"))
    due_date = get_3rd_sunday(year, month_num).strftime("%Y-%m-%d")
    
    contribution = ContributionBase(
        member_id=data.member_id,
        member_name=member["name"],
        amount=data.amount,
        month=data.month,
        status=data.status,
        due_date=due_date
    )
    
    if data.status == "paid":
        contribution.paid_date = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        # Update member's total contributions and capital
        await db.users.update_one(
            {"id": data.member_id},
            {
                "$inc": {
                    "total_contributions": data.amount,
                    "total_capital": data.amount
                }
            }
        )
        # Create transaction
        updated_member = await db.users.find_one({"id": data.member_id}, {"_id": 0})
        tx = TransactionBase(
            member_id=data.member_id,
            member_name=member["name"],
            type="contribution",
            amount=data.amount,
            description=f"Monthly contribution for {data.month}",
            balance_after=updated_member.get("total_capital", 0),
            reference_id=contribution.id
        )
        await db.transactions.insert_one(tx.model_dump())
    
    await db.contributions.insert_one(contribution.model_dump())
    return contribution.model_dump()

@api_router.put("/contributions/{contribution_id}")
async def update_contribution(contribution_id: str, status: str, current_user: dict = Depends(get_admin_user)):
    contribution = await db.contributions.find_one({"id": contribution_id}, {"_id": 0})
    if not contribution:
        raise HTTPException(status_code=404, detail="Contribution not found")
    
    old_status = contribution["status"]
    update_dict = {"status": status}
    
    if status == "paid" and old_status != "paid":
        update_dict["paid_date"] = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        
        # Check if late and apply penalty
        due_date = datetime.strptime(contribution["due_date"], "%Y-%m-%d")
        today = datetime.now(timezone.utc).replace(tzinfo=None)
        if today > due_date:
            days_late = (today - due_date).days
            penalty = days_late * 100  # ₹100 per day
            update_dict["penalty_amount"] = penalty
            update_dict["status"] = "late"
            
            # Update member penalties
            await db.users.update_one(
                {"id": contribution["member_id"]},
                {"$inc": {"total_penalties": penalty}}
            )
            
            # Create penalty transaction
            member = await db.users.find_one({"id": contribution["member_id"]}, {"_id": 0})
            tx = TransactionBase(
                member_id=contribution["member_id"],
                member_name=contribution["member_name"],
                type="penalty",
                amount=penalty,
                description=f"Late payment penalty for {contribution['month']} ({days_late} days)",
                balance_after=member.get("total_capital", 0),
                reference_id=contribution_id
            )
            await db.transactions.insert_one(tx.model_dump())
        
        # Update member's total contributions and capital
        await db.users.update_one(
            {"id": contribution["member_id"]},
            {
                "$inc": {
                    "total_contributions": contribution["amount"],
                    "total_capital": contribution["amount"]
                }
            }
        )
        
        # Create contribution transaction
        updated_member = await db.users.find_one({"id": contribution["member_id"]}, {"_id": 0})
        tx = TransactionBase(
            member_id=contribution["member_id"],
            member_name=contribution["member_name"],
            type="contribution",
            amount=contribution["amount"],
            description=f"Monthly contribution for {contribution['month']}",
            balance_after=updated_member.get("total_capital", 0),
            reference_id=contribution_id
        )
        await db.transactions.insert_one(tx.model_dump())
    
    await db.contributions.update_one({"id": contribution_id}, {"$set": update_dict})
    updated = await db.contributions.find_one({"id": contribution_id}, {"_id": 0})
    return updated

# ============== LOAN ROUTES ==============

@api_router.get("/loans")
async def get_loans(
    member_id: Optional[str] = None,
    status: Optional[str] = None,
    current_user: dict = Depends(get_current_user)
):
    query = {}
    if current_user["role"] != "admin":
        query["member_id"] = current_user["id"]
    elif member_id:
        query["member_id"] = member_id
    if status:
        query["status"] = status
    
    loans = await db.loans.find(query, {"_id": 0}).sort("created_at", -1).to_list(1000)
    return loans

@api_router.get("/loans/{loan_id}")
async def get_loan(loan_id: str, current_user: dict = Depends(get_current_user)):
    loan = await db.loans.find_one({"id": loan_id}, {"_id": 0})
    if not loan:
        raise HTTPException(status_code=404, detail="Loan not found")
    if current_user["role"] != "admin" and loan["member_id"] != current_user["id"]:
        raise HTTPException(status_code=403, detail="Access denied")
    return loan

@api_router.post("/loans")
async def create_loan(data: LoanCreate, current_user: dict = Depends(get_admin_user)):
    member = await db.users.find_one({"id": data.member_id}, {"_id": 0})
    if not member:
        raise HTTPException(status_code=404, detail="Member not found")
    
    # Calculate loan details with CORRECT formula:
    # EMI = (Principal / Tenure) + (Principal * Interest Rate %)
    # Example: ₹1,00,000 loan for 10 months at 1% = ₹10,000 + ₹1,000 = ₹11,000 per month
    principal_per_month = data.amount / data.tenure_months
    interest_per_month = data.amount * (data.interest_rate / 100)  # Flat interest on principal
    emi_amount = round(principal_per_month + interest_per_month, 2)
    total_interest = interest_per_month * data.tenure_months
    total_amount = data.amount + total_interest
    
    loan = LoanBase(
        member_id=data.member_id,
        member_name=member["name"],
        amount=data.amount,
        interest_rate=data.interest_rate,
        tenure_months=data.tenure_months,
        emi_amount=emi_amount,
        total_interest=total_interest,
        total_amount=total_amount,
        remaining_amount=total_amount,
        pending_emis=data.tenure_months
    )
    
    await db.loans.insert_one(loan.model_dump())
    return loan.model_dump()

@api_router.put("/loans/{loan_id}/approve")
async def approve_loan(loan_id: str, approval: LoanApproval, current_user: dict = Depends(get_admin_user)):
    loan = await db.loans.find_one({"id": loan_id}, {"_id": 0})
    if not loan:
        raise HTTPException(status_code=404, detail="Loan not found")
    if loan["status"] != "pending":
        raise HTTPException(status_code=400, detail="Loan is not pending")
    
    update_dict = {
        "status": approval.status,
        "approved_by": current_user["id"],
        "approved_date": datetime.now(timezone.utc).strftime("%Y-%m-%d")
    }
    
    if approval.status == "approved":
        update_dict["status"] = "active"
        update_dict["disbursement_date"] = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        
        # Update member's loan amounts
        await db.users.update_one(
            {"id": loan["member_id"]},
            {
                "$inc": {
                    "total_loans": loan["amount"],
                    "pending_loan": loan["total_amount"]
                }
            }
        )
        
        # Create EMI schedule with 4th Sunday due dates
        disbursement_date = datetime.now(timezone.utc)
        principal_per_emi = loan["amount"] / loan["tenure_months"]
        interest_per_emi = loan["amount"] * (loan["interest_rate"] / 100)  # Flat interest on principal
        
        for i in range(loan["tenure_months"]):
            # Calculate 4th Sunday of each subsequent month
            target_month = disbursement_date.month + i + 1
            target_year = disbursement_date.year
            while target_month > 12:
                target_month -= 12
                target_year += 1
            
            due_date = get_4th_sunday(target_year, target_month)
            
            emi = EMIBase(
                loan_id=loan_id,
                member_id=loan["member_id"],
                member_name=loan["member_name"],
                emi_number=i + 1,
                amount=loan["emi_amount"],
                principal=round(principal_per_emi, 2),
                interest=round(interest_per_emi, 2),
                due_date=due_date.strftime("%Y-%m-%d")
            )
            await db.emis.insert_one(emi.model_dump())
        
        # Create disbursement transaction
        member = await db.users.find_one({"id": loan["member_id"]}, {"_id": 0})
        tx = TransactionBase(
            member_id=loan["member_id"],
            member_name=loan["member_name"],
            type="loan_disbursement",
            amount=loan["amount"],
            description=f"Loan disbursement - {loan['tenure_months']} months at {loan['interest_rate']}%",
            balance_after=member.get("total_capital", 0),
            reference_id=loan_id
        )
        await db.transactions.insert_one(tx.model_dump())
    
    await db.loans.update_one({"id": loan_id}, {"$set": update_dict})
    updated = await db.loans.find_one({"id": loan_id}, {"_id": 0})
    return updated

# ============== EMI ROUTES ==============

@api_router.get("/emis")
async def get_emis(
    loan_id: Optional[str] = None,
    member_id: Optional[str] = None,
    status: Optional[str] = None,
    current_user: dict = Depends(get_current_user)
):
    query = {}
    if current_user["role"] != "admin":
        query["member_id"] = current_user["id"]
    else:
        if loan_id:
            query["loan_id"] = loan_id
        if member_id:
            query["member_id"] = member_id
    if status:
        query["status"] = status
    
    emis = await db.emis.find(query, {"_id": 0}).sort("emi_number", 1).to_list(1000)
    return emis

@api_router.put("/emis/{emi_id}/pay")
async def pay_emi(emi_id: str, payment: EMIPayment, current_user: dict = Depends(get_admin_user)):
    emi = await db.emis.find_one({"id": emi_id}, {"_id": 0})
    if not emi:
        raise HTTPException(status_code=404, detail="EMI not found")
    if emi["status"] == "paid":
        raise HTTPException(status_code=400, detail="EMI already paid")
    
    paid_date = payment.paid_date or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    paid_datetime = datetime.strptime(paid_date, "%Y-%m-%d")
    due_datetime = datetime.strptime(emi["due_date"], "%Y-%m-%d")
    
    # Calculate penalty if paid after 4th Sunday (due date)
    penalty_amount = 0
    if paid_datetime > due_datetime:
        days_late = (paid_datetime - due_datetime).days
        penalty_amount = days_late * 100  # ₹100 per day penalty
    
    emi_update = {"status": "paid", "paid_date": paid_date}
    if penalty_amount > 0:
        emi_update["penalty_amount"] = penalty_amount
    
    await db.emis.update_one({"id": emi_id}, {"$set": emi_update})
    
    # Update loan
    loan = await db.loans.find_one({"id": emi["loan_id"]}, {"_id": 0})
    new_paid = loan["paid_amount"] + emi["amount"]
    new_remaining = loan["remaining_amount"] - emi["amount"]
    new_paid_emis = loan["paid_emis"] + 1
    new_pending_emis = loan["pending_emis"] - 1
    
    loan_update = {
        "paid_amount": new_paid,
        "remaining_amount": new_remaining,
        "paid_emis": new_paid_emis,
        "pending_emis": new_pending_emis
    }
    
    if new_pending_emis == 0:
        loan_update["status"] = "closed"
    
    await db.loans.update_one({"id": emi["loan_id"]}, {"$set": loan_update})
    
    # Update member's pending loan and penalties
    member_update = {"$inc": {"pending_loan": -emi["amount"]}}
    if penalty_amount > 0:
        member_update["$inc"]["total_penalties"] = penalty_amount
    
    await db.users.update_one({"id": emi["member_id"]}, member_update)
    
    # Create EMI payment transaction
    member = await db.users.find_one({"id": emi["member_id"]}, {"_id": 0})
    tx = TransactionBase(
        member_id=emi["member_id"],
        member_name=emi["member_name"],
        type="emi_payment",
        amount=emi["amount"],
        description=f"EMI #{emi['emi_number']} payment (Principal: ₹{emi['principal']}, Interest: ₹{emi['interest']})",
        balance_after=member.get("total_capital", 0),
        reference_id=emi_id
    )
    await db.transactions.insert_one(tx.model_dump())
    
    # Create penalty transaction if applicable
    if penalty_amount > 0:
        tx_penalty = TransactionBase(
            member_id=emi["member_id"],
            member_name=emi["member_name"],
            type="penalty",
            amount=penalty_amount,
            description=f"Late EMI payment penalty ({(paid_datetime - due_datetime).days} days late) for EMI #{emi['emi_number']}",
            balance_after=member.get("total_capital", 0),
            reference_id=emi_id
        )
        await db.transactions.insert_one(tx_penalty.model_dump())
    await db.transactions.insert_one(tx.model_dump())
    
    # Create interest transaction
    tx_interest = TransactionBase(
        member_id=emi["member_id"],
        member_name=emi["member_name"],
        type="interest",
        amount=emi["interest"],
        description=f"Interest earned from EMI #{emi['emi_number']}",
        balance_after=member.get("total_capital", 0),
        reference_id=emi_id
    )
    await db.transactions.insert_one(tx_interest.model_dump())
    
    updated = await db.emis.find_one({"id": emi_id}, {"_id": 0})
    return updated

# ============== TRANSACTION ROUTES ==============

@api_router.get("/transactions")
async def get_transactions(
    member_id: Optional[str] = None,
    type: Optional[str] = None,
    current_user: dict = Depends(get_current_user)
):
    query = {}
    if current_user["role"] != "admin":
        query["member_id"] = current_user["id"]
    elif member_id:
        query["member_id"] = member_id
    if type:
        query["type"] = type
    
    transactions = await db.transactions.find(query, {"_id": 0}).sort("created_at", -1).to_list(1000)
    return transactions

# ============== TICKET ROUTES ==============

@api_router.get("/tickets")
async def get_tickets(current_user: dict = Depends(get_admin_user)):
    tickets = await db.tickets.find({}, {"_id": 0}).sort("created_at", -1).to_list(1000)
    return tickets

@api_router.post("/tickets/generate")
async def generate_ticket(current_user: dict = Depends(get_admin_user)):
    # Get all active members
    members = await db.users.find(
        {"role": "member", "is_active": True},
        {"_id": 0, "password_hash": 0}
    ).to_list(1000)
    
    if not members:
        raise HTTPException(status_code=400, detail="No active members found")
    
    # Randomly select a member
    selected = random.choice(members)
    
    # Get available fund pool
    stats = await get_dashboard_stats_helper()
    
    ticket = TicketBase(
        selected_member_id=selected["id"],
        selected_member_name=selected["name"],
        amount=stats["available_balance"],
        created_by=current_user["id"]
    )
    
    await db.tickets.insert_one(ticket.model_dump())
    return ticket.model_dump()

# ============== REMINDER ROUTES ==============

@api_router.get("/reminders")
async def get_reminders(current_user: dict = Depends(get_admin_user)):
    reminders = []
    today = datetime.now(timezone.utc)
    current_month = today.strftime("%Y-%m")
    
    # Check for pending contributions
    pending_contributions = await db.contributions.find(
        {"status": "pending", "month": current_month},
        {"_id": 0}
    ).to_list(1000)
    
    if pending_contributions:
        member_names = [c["member_name"] for c in pending_contributions]
        reminders.append({
            "id": str(uuid.uuid4()),
            "type": "contribution",
            "title": "Pending Contributions",
            "message": f"{len(pending_contributions)} members have pending contributions for {current_month}",
            "members": member_names,
            "count": len(pending_contributions),
            "priority": "high"
        })
    
    # Check for upcoming EMIs (next 7 days)
    next_week = (today + timedelta(days=7)).strftime("%Y-%m-%d")
    today_str = today.strftime("%Y-%m-%d")
    
    upcoming_emis = await db.emis.find(
        {
            "status": "pending",
            "due_date": {"$lte": next_week, "$gte": today_str}
        },
        {"_id": 0}
    ).to_list(1000)
    
    if upcoming_emis:
        member_names = list(set([e["member_name"] for e in upcoming_emis]))
        reminders.append({
            "id": str(uuid.uuid4()),
            "type": "emi",
            "title": "Upcoming EMI Payments",
            "message": f"{len(upcoming_emis)} EMI payments due in the next 7 days",
            "members": member_names,
            "count": len(upcoming_emis),
            "priority": "medium"
        })
    
    # Check for overdue EMIs
    overdue_emis = await db.emis.find(
        {
            "status": "pending",
            "due_date": {"$lt": today_str}
        },
        {"_id": 0}
    ).to_list(1000)
    
    if overdue_emis:
        member_names = list(set([e["member_name"] for e in overdue_emis]))
        reminders.append({
            "id": str(uuid.uuid4()),
            "type": "overdue",
            "title": "Overdue EMI Payments",
            "message": f"{len(overdue_emis)} EMI payments are overdue!",
            "members": member_names,
            "count": len(overdue_emis),
            "priority": "critical"
        })
    
    # Check if 3rd Sunday reminder
    third_sunday = get_3rd_sunday(today.year, today.month)
    days_until = (third_sunday.date() - today.date()).days
    if 0 <= days_until <= 3:
        reminders.append({
            "id": str(uuid.uuid4()),
            "type": "contribution_reminder",
            "title": "Monthly Contribution Reminder",
            "message": f"3rd Sunday is {'today' if days_until == 0 else f'in {days_until} days'}! Time to remind members about monthly contribution.",
            "members": [],
            "count": 0,
            "priority": "info"
        })
    
    # Check if 4th Sunday reminder for EMI
    fourth_sunday = get_4th_sunday(today.year, today.month)
    days_until_emi = (fourth_sunday.date() - today.date()).days
    if 0 <= days_until_emi <= 3:
        reminders.append({
            "id": str(uuid.uuid4()),
            "type": "emi_reminder",
            "title": "EMI Payment Reminder",
            "message": f"4th Sunday is {'today' if days_until_emi == 0 else f'in {days_until_emi} days'}! Time to remind members about EMI payments.",
            "members": [],
            "count": 0,
            "priority": "info"
        })
    
    return reminders

@api_router.get("/reminders/generate-message")
async def generate_reminder_message(current_user: dict = Depends(get_admin_user)):
    """Generate reminder messages for all members to be copied to WhatsApp"""
    today = datetime.now(timezone.utc)
    current_month = today.strftime("%Y-%m")
    month_name = today.strftime("%B %Y")
    
    messages = []
    
    # Header
    messages.append("🙏 *श्री भवानी सेल्फ हेल्प ग्रुप*")
    messages.append("━━━━━━━━━━━━━━━━━━━━")
    messages.append("")
    
    # Check for pending contributions this month
    pending_contributions = await db.contributions.find(
        {"status": "pending", "month": current_month},
        {"_id": 0}
    ).to_list(1000)
    
    # Get contribution due date (3rd Sunday)
    third_sunday = get_3rd_sunday(today.year, today.month)
    contrib_due = third_sunday.strftime("%d %B %Y")
    
    if pending_contributions:
        messages.append(f"📅 *Monthly Contribution Reminder - {month_name}*")
        messages.append(f"Due Date: {contrib_due} (3rd Sunday)")
        messages.append(f"Amount: ₹1,000")
        messages.append("")
        messages.append("*Members with Pending Contribution:*")
        for i, c in enumerate(pending_contributions, 1):
            messages.append(f"{i}. {c['member_name']}")
        messages.append("")
        messages.append("⚠️ Late payment penalty: ₹100 per day after due date")
        messages.append("")
    
    # Check for pending EMIs
    pending_emis = await db.emis.find(
        {"status": "pending"},
        {"_id": 0}
    ).to_list(1000)
    
    # Group EMIs by member
    emi_by_member = {}
    for emi in pending_emis:
        member_name = emi["member_name"]
        if member_name not in emi_by_member:
            emi_by_member[member_name] = []
        emi_by_member[member_name].append(emi)
    
    if emi_by_member:
        # Get 4th Sunday of current month
        fourth_sunday = get_4th_sunday(today.year, today.month)
        emi_due = fourth_sunday.strftime("%d %B %Y")
        
        messages.append("━━━━━━━━━━━━━━━━━━━━")
        messages.append(f"💰 *EMI Payment Reminder*")
        messages.append(f"Due Date: {emi_due} (4th Sunday)")
        messages.append("")
        messages.append("*Members with Pending EMI:*")
        
        for member_name, emis in emi_by_member.items():
            # Get the next pending EMI
            next_emi = min(emis, key=lambda x: x["emi_number"])
            messages.append(f"• {member_name}")
            messages.append(f"  EMI #{next_emi['emi_number']}: ₹{next_emi['amount']:,.0f}")
            messages.append(f"  (Principal: ₹{next_emi['principal']:,.0f} + Interest: ₹{next_emi['interest']:,.0f})")
        
        messages.append("")
        messages.append("⚠️ Late payment penalty: ₹100 per day after due date")
        messages.append("")
    
    # Check for overdue EMIs
    today_str = today.strftime("%Y-%m-%d")
    overdue_emis = [e for e in pending_emis if e["due_date"] < today_str]
    
    if overdue_emis:
        messages.append("━━━━━━━━━━━━━━━━━━━━")
        messages.append("🚨 *OVERDUE PAYMENTS*")
        messages.append("")
        
        overdue_by_member = {}
        for emi in overdue_emis:
            member_name = emi["member_name"]
            if member_name not in overdue_by_member:
                overdue_by_member[member_name] = []
            overdue_by_member[member_name].append(emi)
        
        for member_name, emis in overdue_by_member.items():
            total_overdue = sum(e["amount"] for e in emis)
            # Calculate penalty
            total_penalty = 0
            for e in emis:
                due_date = datetime.strptime(e["due_date"], "%Y-%m-%d")
                days_late = (today.replace(tzinfo=None) - due_date).days
                total_penalty += days_late * 100
            
            messages.append(f"• {member_name}")
            messages.append(f"  Overdue: ₹{total_overdue:,.0f}")
            messages.append(f"  Penalty (estimated): ₹{total_penalty:,.0f}")
        messages.append("")
    
    # Footer
    messages.append("━━━━━━━━━━━━━━━━━━━━")
    messages.append("Please make your payments on time to avoid penalties.")
    messages.append("Contact admin for any queries. 🙏")
    
    return {
        "message": "\n".join(messages),
        "stats": {
            "pending_contributions": len(pending_contributions),
            "pending_emis": len(emi_by_member),
            "overdue_emis": len(overdue_emis)
        }
    }

# ============== DASHBOARD STATS ==============

async def get_dashboard_stats_helper():
    # Total members
    total_members = await db.users.count_documents({"role": "member"})
    active_members = await db.users.count_documents({"role": "member", "is_active": True})
    
    # Fund calculations
    members = await db.users.find({"role": "member"}, {"_id": 0}).to_list(1000)
    total_capital = sum(m.get("total_capital", 0) for m in members)
    
    # Active loans
    active_loans = await db.loans.find({"status": "active"}, {"_id": 0}).to_list(1000)
    total_active_loans = len(active_loans)
    total_loan_amount = sum(l.get("remaining_amount", 0) for l in active_loans)
    
    # Get custom available balance from settings if set
    settings = await db.settings.find_one({"key": "available_balance"}, {"_id": 0})
    if settings:
        available_balance = settings.get("value", 0)
    else:
        # Default: calculate from capital - disbursed loans
        disbursed_amount = sum(l.get("amount", 0) for l in active_loans)
        available_balance = total_capital - disbursed_amount
    
    # Profit calculations
    interest_txs = await db.transactions.find({"type": "interest"}, {"_id": 0}).to_list(1000)
    total_interest = sum(t.get("amount", 0) for t in interest_txs)
    
    penalty_txs = await db.transactions.find({"type": "penalty"}, {"_id": 0}).to_list(1000)
    total_penalties = sum(t.get("amount", 0) for t in penalty_txs)
    
    total_profit = total_interest + total_penalties
    
    # Monthly data for charts
    monthly_contributions = await db.contributions.aggregate([
        {"$match": {"status": {"$in": ["paid", "late"]}}},
        {"$group": {"_id": "$month", "total": {"$sum": "$amount"}}},
        {"$sort": {"_id": 1}}
    ]).to_list(12)
    
    return {
        "total_members": total_members,
        "active_members": active_members,
        "total_fund_pool": total_capital,
        "available_balance": max(0, available_balance),
        "total_active_loans": total_active_loans,
        "total_loan_amount": total_loan_amount,
        "total_interest_earned": total_interest,
        "total_penalties_collected": total_penalties,
        "total_profit": total_profit,
        "monthly_contributions": [{"month": m["_id"], "amount": m["total"]} for m in monthly_contributions]
    }

@api_router.get("/dashboard/stats")
async def get_dashboard_stats(current_user: dict = Depends(get_admin_user)):
    return await get_dashboard_stats_helper()

@api_router.get("/dashboard/member-stats")
async def get_member_stats(current_user: dict = Depends(get_current_user)):
    member_id = current_user["id"]
    member = await db.users.find_one({"id": member_id}, {"_id": 0, "password_hash": 0})
    
    # Get member's loans
    loans = await db.loans.find({"member_id": member_id}, {"_id": 0}).to_list(100)
    active_loan = next((l for l in loans if l["status"] == "active"), None)
    
    # Get member's contributions
    contributions = await db.contributions.find({"member_id": member_id}, {"_id": 0}).sort("month", -1).to_list(100)
    
    # Get member's EMIs
    emis = []
    if active_loan:
        emis = await db.emis.find({"loan_id": active_loan["id"]}, {"_id": 0}).sort("emi_number", 1).to_list(100)
    
    # Get member's transactions (passbook)
    transactions = await db.transactions.find({"member_id": member_id}, {"_id": 0}).sort("created_at", -1).to_list(100)
    
    return {
        "member": member,
        "total_capital": member.get("total_capital", 0),
        "total_contributions": member.get("total_contributions", 0),
        "total_loans": member.get("total_loans", 0),
        "pending_loan": member.get("pending_loan", 0),
        "total_penalties": member.get("total_penalties", 0),
        "active_loan": active_loan,
        "loans": loans,
        "contributions": contributions,
        "emis": emis,
        "transactions": transactions
    }

@api_router.get("/public/stats")
async def get_public_stats():
    total_members = await db.users.count_documents({"role": "member"})
    members = await db.users.find({"role": "member"}, {"_id": 0}).to_list(1000)
    total_fund = sum(m.get("total_capital", 0) for m in members)
    active_loans = await db.loans.count_documents({"status": "active"})
    
    interest_txs = await db.transactions.find({"type": "interest"}, {"_id": 0}).to_list(1000)
    penalty_txs = await db.transactions.find({"type": "penalty"}, {"_id": 0}).to_list(1000)
    total_profit = sum(t.get("amount", 0) for t in interest_txs) + sum(t.get("amount", 0) for t in penalty_txs)
    
    return {
        "total_members": total_members,
        "total_fund_pool": total_fund,
        "active_loans": active_loans,
        "total_profit": total_profit
    }

# ============== SETTINGS (Available Balance) ==============

class BalanceUpdate(BaseModel):
    available_balance: float

@api_router.put("/settings/balance")
async def update_available_balance(data: BalanceUpdate, current_user: dict = Depends(get_admin_user)):
    """Update the available balance (admin only)"""
    await db.settings.update_one(
        {"key": "available_balance"},
        {"$set": {"key": "available_balance", "value": data.available_balance}},
        upsert=True
    )
    return {"message": "Balance updated successfully", "available_balance": data.available_balance}

@api_router.get("/settings/balance")
async def get_available_balance():
    """Get the available balance"""
    settings = await db.settings.find_one({"key": "available_balance"}, {"_id": 0})
    if settings:
        return {"available_balance": settings.get("value", 0)}
    return {"available_balance": 0}

# ============== SEED DATA ==============

@api_router.post("/seed")
async def seed_data():
    # Check if data already exists
    existing = await db.users.count_documents({})
    if existing > 0:
        return {"message": "Data already exists"}
    
    # Create admin
    admin = UserBase(
        phone="9999999999",
        name="Admin",
        role="admin"
    )
    admin_dict = admin.model_dump()
    admin_dict["password_hash"] = get_password_hash("admin123")
    admin_dict["total_capital"] = 0
    admin_dict["total_contributions"] = 0
    admin_dict["total_loans"] = 0
    admin_dict["pending_loan"] = 0
    admin_dict["total_penalties"] = 0
    await db.users.insert_one(admin_dict)
    
    # REAL MEMBER DATA from Shri Bhavani Self Help Group
    # Each member invested ₹50,000 initially and pays ₹1,000 monthly contribution
    # Updated with 2nd meeting data (22 Feb 2026)
    members_data = [
        # Ambadas Kathare got a new loan of ₹1,00,000 on 22 Feb 2026
        {"name": "Ambadas Kathare", "phone": "9448652615", "initial_capital": 50000, "loan": {"amount": 100000, "tenure": 10, "paid_emis": 0, "start_date": "2026-02-22"}},
        {"name": "Ramesh Mahindrakar", "phone": "8050960482", "initial_capital": 50000, "loan": None},
        {"name": "Rohan Mahindrakar", "phone": "9110278059", "initial_capital": 50000, "loan": {"amount": 100000, "tenure": 10, "paid_emis": 1, "start_date": "2026-01-25"}},
        {"name": "Rajesh Rangdal", "phone": "8867983095", "initial_capital": 50000, "loan": None},
        {"name": "Devidar Rangdal", "phone": "9036269559", "initial_capital": 50000, "loan": None},
        {"name": "Madhukar Rangdal", "phone": "9241286185", "initial_capital": 50000, "loan": {"amount": 100000, "tenure": 10, "paid_emis": 1, "start_date": "2026-01-25"}},
        {"name": "Bharath Khamitkar", "phone": "9036269560", "initial_capital": 50000, "loan": None},
        {"name": "Sourabh Rangdal", "phone": "9538185555", "initial_capital": 50000, "loan": {"amount": 100000, "tenure": 10, "paid_emis": 1, "start_date": "2026-01-25"}},
        {"name": "Sanjeev Jhaveri", "phone": "9741096750", "initial_capital": 50000, "loan": {"amount": 100000, "tenure": 10, "paid_emis": 1, "start_date": "2026-01-25"}},
        {"name": "Yogesh Sugandhi", "phone": "9480409798", "initial_capital": 50000, "loan": None},
        {"name": "Vithal Rangdal", "phone": "8073070203", "initial_capital": 50000, "loan": None},
        {"name": "Srinivas Pukale", "phone": "9916269456", "initial_capital": 50000, "loan": None},
        {"name": "Sanjaykumar Uttarkar", "phone": "9916269457", "initial_capital": 50000, "loan": None},
        {"name": "Kumal Bedre", "phone": "9916269458", "initial_capital": 50000, "loan": None},
        {"name": "Hrishikesh Pukale", "phone": "9035135041", "initial_capital": 50000, "loan": {"amount": 200000, "tenure": 10, "paid_emis": 1, "start_date": "2026-01-25"}},
        {"name": "Atish Chawan", "phone": "9845068830", "initial_capital": 50000, "loan": None},
        {"name": "Manikprabhu Pawar", "phone": "9590305781", "initial_capital": 50000, "loan": {"amount": 100000, "tenure": 10, "paid_emis": 1, "start_date": "2026-01-25"}},
        {"name": "Ashish Telkar", "phone": "9916303040", "initial_capital": 50000, "loan": {"amount": 200000, "tenure": 16, "paid_emis": 1, "start_date": "2026-01-25"}},
        {"name": "Rahul Rangdal", "phone": "9845068831", "initial_capital": 50000, "loan": None},
        {"name": "Mouneshwar Mahindrakar", "phone": "9742781829", "initial_capital": 50000, "loan": {"amount": 100000, "tenure": 10, "paid_emis": 1, "start_date": "2026-01-25"}},
    ]
    
    member_ids = []
    member_dict_list = []
    for m in members_data:
        member = UserBase(
            phone=m["phone"],
            name=m["name"],
            role="member",
            initial_capital=m["initial_capital"]
        )
        member_dict = member.model_dump()
        member_dict["password_hash"] = get_password_hash("member123")
        # Capital balance = Initial + Feb contribution = 50000 + 1000 = 51000
        member_dict["total_capital"] = m["initial_capital"] + 1000
        member_dict["total_contributions"] = m["initial_capital"] + 1000
        member_dict["total_loans"] = m["loan"]["amount"] if m["loan"] else 0
        member_dict["pending_loan"] = 0  # Will be updated when loan is created
        member_dict["total_penalties"] = 0
        await db.users.insert_one(member_dict)
        member_ids.append(member.id)
        member_dict_list.append({"id": member.id, **m})
        
        # Create initial capital transaction
        tx = TransactionBase(
            member_id=member.id,
            member_name=m["name"],
            type="contribution",
            amount=m["initial_capital"],
            description="Initial capital contribution",
            balance_after=m["initial_capital"]
        )
        await db.transactions.insert_one(tx.model_dump())
    
    # Create February 2026 contribution for all members (current month)
    current_month = "2026-02"
    due_date = get_3rd_sunday(2026, 2).strftime("%Y-%m-%d")
    for i, mid in enumerate(member_ids):
        member = members_data[i]
        contrib = ContributionBase(
            member_id=mid,
            member_name=member["name"],
            amount=1000,
            month=current_month,
            status="paid",
            paid_date="2026-02-15",
            due_date=due_date
        )
        await db.contributions.insert_one(contrib.model_dump())
        
        # Create contribution transaction
        tx = TransactionBase(
            member_id=mid,
            member_name=member["name"],
            type="contribution",
            amount=1000,
            description=f"Monthly contribution for {current_month}",
            balance_after=member["initial_capital"] + 1000
        )
        await db.transactions.insert_one(tx.model_dump())
    
    # Create loans for members who have active loans (9 members total now including Ambadas)
    interest_rate = 1.0  # 1% monthly flat rate
    
    for i, member_data in enumerate(member_dict_list):
        if member_data.get("loan") is None:
            continue
            
        loan_info = member_data["loan"]
        member_id = member_data["id"]
        member_name = member_data["name"]
        loan_amount = loan_info["amount"]
        tenure = loan_info["tenure"]
        paid_emis = loan_info["paid_emis"]
        start_date_str = loan_info.get("start_date", "2026-01-25")
        
        # Parse disbursement date for EMI schedule
        disbursement_date = datetime.strptime(start_date_str, "%Y-%m-%d")
        
        # CORRECT CALCULATION:
        # Principal per EMI = Amount / Tenure
        # Interest per EMI = Amount * 1% (flat on principal)
        # Total EMI = Principal + Interest
        principal_per_emi = loan_amount / tenure
        interest_per_emi = loan_amount * (interest_rate / 100)
        emi_amount = principal_per_emi + interest_per_emi
        total_interest = interest_per_emi * tenure
        total_amount = loan_amount + total_interest
        
        # Calculate paid and remaining amounts - remaining is PRINCIPAL remaining
        paid_principal = principal_per_emi * paid_emis
        paid_interest = interest_per_emi * paid_emis
        paid_amount = emi_amount * paid_emis
        remaining_principal = loan_amount - paid_principal  # This is what member still owes
        pending_emis = tenure - paid_emis
        
        loan = LoanBase(
            member_id=member_id,
            member_name=member_name,
            amount=loan_amount,
            interest_rate=interest_rate,
            tenure_months=tenure,
            emi_amount=round(emi_amount, 2),
            total_interest=round(total_interest, 2),
            total_amount=round(total_amount, 2),
            remaining_amount=round(remaining_principal, 2),  # Remaining PRINCIPAL
            paid_amount=round(paid_amount, 2),
            paid_emis=paid_emis,
            pending_emis=pending_emis,
            status="active",
            approved_by=admin.id,
            approved_date=start_date_str,
            disbursement_date=start_date_str
        )
        await db.loans.insert_one(loan.model_dump())
        
        # Update member loan amounts
        await db.users.update_one(
            {"id": member_id},
            {"$set": {"pending_loan": round(remaining_principal, 2)}}
        )
        
        # Create EMI schedule with 4th Sunday due dates
        for emi_num in range(tenure):
            target_month = disbursement_date.month + emi_num + 1
            target_year = disbursement_date.year
            while target_month > 12:
                target_month -= 12
                target_year += 1
            
            due_date = get_4th_sunday(target_year, target_month)
            is_paid = emi_num < paid_emis
            
            emi = EMIBase(
                loan_id=loan.id,
                member_id=member_id,
                member_name=member_name,
                emi_number=emi_num + 1,
                amount=round(emi_amount, 2),
                principal=round(principal_per_emi, 2),
                interest=round(interest_per_emi, 2),
                due_date=due_date.strftime("%Y-%m-%d"),
                status="paid" if is_paid else "pending",
                paid_date=due_date.strftime("%Y-%m-%d") if is_paid else None
            )
            await db.emis.insert_one(emi.model_dump())
            
            if is_paid:
                # Create EMI payment transaction
                tx = TransactionBase(
                    member_id=member_id,
                    member_name=member_name,
                    type="emi_payment",
                    amount=round(emi_amount, 2),
                    description=f"EMI #{emi_num+1} payment (Principal: ₹{principal_per_emi:.0f}, Interest: ₹{interest_per_emi:.0f})",
                    balance_after=member_data["initial_capital"] + 1000
                )
                await db.transactions.insert_one(tx.model_dump())
                
                # Create interest transaction
                tx_int = TransactionBase(
                    member_id=member_id,
                    member_name=member_name,
                    type="interest",
                    amount=round(interest_per_emi, 2),
                    description=f"Interest earned from EMI #{emi_num+1}",
                    balance_after=member_data["initial_capital"] + 1000
                )
                await db.transactions.insert_one(tx_int.model_dump())
        
        # Create loan disbursement transaction
        tx = TransactionBase(
            member_id=member_id,
            member_name=member_name,
            type="loan_disbursement",
            amount=loan_amount,
            description=f"Loan disbursement - {tenure} months at {interest_rate}% (EMI: ₹{emi_amount:.0f})",
            balance_after=member_data["initial_capital"] + 1000
        )
        await db.transactions.insert_one(tx.model_dump())
    
    return {"message": "Real data seeded successfully with 20 members, 9 active loans, and Feb 2026 contribution"}

# ============== REPORTS ==============

@api_router.get("/reports/member-statement/{member_id}")
async def get_member_statement(member_id: str, current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "admin" and current_user["id"] != member_id:
        raise HTTPException(status_code=403, detail="Access denied")
    
    member = await db.users.find_one({"id": member_id}, {"_id": 0, "password_hash": 0})
    if not member:
        raise HTTPException(status_code=404, detail="Member not found")
    
    contributions = await db.contributions.find({"member_id": member_id}, {"_id": 0}).sort("month", -1).to_list(100)
    loans = await db.loans.find({"member_id": member_id}, {"_id": 0}).to_list(100)
    transactions = await db.transactions.find({"member_id": member_id}, {"_id": 0}).sort("created_at", -1).to_list(100)
    
    return {
        "member": member,
        "contributions": contributions,
        "loans": loans,
        "transactions": transactions,
        "generated_at": datetime.now(timezone.utc).isoformat()
    }

@api_router.get("/reports/loans")
async def get_loan_report(current_user: dict = Depends(get_admin_user)):
    loans = await db.loans.find({}, {"_id": 0}).to_list(1000)
    
    summary = {
        "total_loans": len(loans),
        "pending_loans": len([l for l in loans if l["status"] == "pending"]),
        "active_loans": len([l for l in loans if l["status"] == "active"]),
        "closed_loans": len([l for l in loans if l["status"] == "closed"]),
        "total_disbursed": sum(l["amount"] for l in loans if l["status"] in ["active", "closed"]),
        "total_outstanding": sum(l["remaining_amount"] for l in loans if l["status"] == "active"),
        "total_interest_earned": sum(l["total_interest"] - (l["remaining_amount"] - l["amount"] if l["status"] == "active" else 0) for l in loans)
    }
    
    return {
        "summary": summary,
        "loans": loans,
        "generated_at": datetime.now(timezone.utc).isoformat()
    }

@api_router.get("/reports/contributions")
async def get_contribution_report(current_user: dict = Depends(get_admin_user)):
    contributions = await db.contributions.find({}, {"_id": 0}).to_list(1000)
    
    summary = {
        "total_contributions": len(contributions),
        "paid": len([c for c in contributions if c["status"] == "paid"]),
        "pending": len([c for c in contributions if c["status"] == "pending"]),
        "late": len([c for c in contributions if c["status"] == "late"]),
        "total_amount": sum(c["amount"] for c in contributions if c["status"] in ["paid", "late"]),
        "total_penalties": sum(c.get("penalty_amount", 0) for c in contributions)
    }
    
    return {
        "summary": summary,
        "contributions": contributions,
        "generated_at": datetime.now(timezone.utc).isoformat()
    }

@api_router.get("/reports/profit")
async def get_profit_report(current_user: dict = Depends(get_admin_user)):
    interest_txs = await db.transactions.find({"type": "interest"}, {"_id": 0}).to_list(1000)
    penalty_txs = await db.transactions.find({"type": "penalty"}, {"_id": 0}).to_list(1000)
    
    # Group by month
    monthly_interest = {}
    for tx in interest_txs:
        month = tx["created_at"][:7]
        monthly_interest[month] = monthly_interest.get(month, 0) + tx["amount"]
    
    monthly_penalties = {}
    for tx in penalty_txs:
        month = tx["created_at"][:7]
        monthly_penalties[month] = monthly_penalties.get(month, 0) + tx["amount"]
    
    return {
        "total_interest": sum(t["amount"] for t in interest_txs),
        "total_penalties": sum(t["amount"] for t in penalty_txs),
        "total_profit": sum(t["amount"] for t in interest_txs) + sum(t["amount"] for t in penalty_txs),
        "monthly_interest": [{"month": k, "amount": v} for k, v in sorted(monthly_interest.items())],
        "monthly_penalties": [{"month": k, "amount": v} for k, v in sorted(monthly_penalties.items())],
        "generated_at": datetime.now(timezone.utc).isoformat()
    }

# Include router and middleware
app.include_router(api_router)

app.add_middleware(
    CORSMiddleware,
    allow_credentials=True,
    allow_origins=os.environ.get('CORS_ORIGINS', '*').split(','),
    allow_methods=["*"],
    allow_headers=["*"],
)

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

@app.on_event("shutdown")
async def shutdown_db_client():
    client.close()
