
from sqlalchemy import Column, Integer, String, Text
from database import Base


class Bug(Base):
    __tablename__ = "bugs"

    id = Column(Integer, primary_key=True, index=True)
    title = Column(String(255), nullable=False)
    description = Column(Text, nullable=False)
    screenshot = Column(String(500), nullable=True)
    status = Column(String(50), default="Waiting")
    ai_analysis = Column(Text, nullable=True)


class CodeScan(Base):
    __tablename__ = "code_scans"

    id = Column(Integer, primary_key=True, index=True)
    language = Column(String(50), nullable=False)
    code = Column(Text, nullable=False)
    scan_result = Column(Text, nullable=False)
    created_at = Column(String(50), nullable=False)
