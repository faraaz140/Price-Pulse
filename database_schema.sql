-- MySQL table structure for Price Pulse application
-- Run this SQL to create the necessary tables

-- Main sneaker data table (imported from Kaggle dataset)
CREATE TABLE IF NOT EXISTS sneakers (
    id INT AUTO_INCREMENT PRIMARY KEY,
    date DATE,
    brand VARCHAR(100),
    sneaker_name VARCHAR(255),
    sale_price DECIMAL(10,2),
    retail_price DECIMAL(10,2),
    release_date DATE,
    shoe_size DECIMAL(3,1),
    buyer_region VARCHAR(100),
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_brand_name (brand, sneaker_name),
    INDEX idx_date (date)
);

-- Prediction logs table to track model predictions
CREATE TABLE IF NOT EXISTS prediction_logs (
    prediction_id INT AUTO_INCREMENT PRIMARY KEY,
    sneaker_name VARCHAR(255) NOT NULL,
    predicted_price DECIMAL(10,2) NOT NULL,
    actual_market_price DECIMAL(10,2),
    deviation_percent DECIMAL(5,2),
    severity ENUM('LOW', 'MEDIUM', 'HIGH'),
    confidence_lower DECIMAL(10,2),
    confidence_upper DECIMAL(10,2),
    trend VARCHAR(20),
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_created_at (created_at),
    INDEX idx_severity (severity),
    INDEX idx_sneaker_name (sneaker_name)
);

-- Model metrics table to store calculated metrics
CREATE TABLE IF NOT EXISTS model_metrics (
    id INT AUTO_INCREMENT PRIMARY KEY,
    metric_date DATE NOT NULL,
    rmse DECIMAL(10,4),
    mae DECIMAL(10,4),
    accuracy_percent DECIMAL(5,2),
    predictions_today INT DEFAULT 0,
    avg_confidence_percent DECIMAL(5,2),
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    UNIQUE KEY unique_date (metric_date)
);