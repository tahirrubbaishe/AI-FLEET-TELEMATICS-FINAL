from sqlalchemy import Column, Integer, String, Float, DateTime, ForeignKey, JSON, Boolean
from sqlalchemy.orm import relationship
from datetime import datetime
from app.db import Base # Aapke project ke hisaab se Base import karein

class WorkOrder(Base):
    __tablename__ = "work_orders"

    id = Column(Integer, primary_key=True, index=True)
    vehicle_id = Column(Integer, ForeignKey("business.vehicle_registry.id")) # Vehicle Registry ID
    driver_id = Column(Integer, ForeignKey("business.driver.id"))
    workshop_id = Column(Integer)
    
    type = Column(String) # e.g., "Oil Change", "Brake Repair"
    status = Column(String, default="Pending") # Pending, In Transit, In Progress, Awaiting Approval, Completed, Rejected
    priority = Column(String, default="Medium") # Low, Medium, High, Critical
    
    total_cost = Column(Float, default=0.0)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    # Relationships (Optional but good)
    inspections = relationship("Inspection", back_populates="work_order")
    work_logs = relationship("WorkLog", back_populates="work_order")

class Inspection(Base):
    __tablename__ = "inspections"

    id = Column(Integer, primary_key=True, index=True)
    work_order_id = Column(Integer, ForeignKey("work_orders.id"))
    type = Column(String) # "pre" or "post"
    
    odometer = Column(Float)
    issues = Column(String, nullable=True)
    pass_status = Column(Boolean, nullable=True) # True/False for post-inspection
    
    checklist = Column(JSON, nullable=True) # Store checklist items
    photos = Column(JSON, nullable=True) # List of photo URLs
    created_at = Column(DateTime, default=datetime.utcnow)

    work_order = relationship("WorkOrder", back_populates="inspections")

class WorkLog(Base):
    __tablename__ = "work_logs"

    id = Column(Integer, primary_key=True, index=True)
    work_order_id = Column(Integer, ForeignKey("work_orders.id"))
    
    description = Column(String)
    parts_used = Column(JSON, nullable=True) # List of parts
    cost = Column(Float)
    photos = Column(JSON, nullable=True) # Photos of work done
    created_at = Column(DateTime, default=datetime.utcnow)

    work_order = relationship("WorkOrder", back_populates="work_logs")