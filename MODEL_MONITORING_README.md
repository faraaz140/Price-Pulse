# Price Pulse - Model Monitoring Setup

This document explains how to set up the PHP and MySQL backend for the Model Monitoring page in your Price Pulse application.

## Prerequisites

- PHP 7.4 or higher
- MySQL 5.7 or higher
- Python 3.8+ with scikit-learn
- Trained Random Forest model (`stockx_price_predictor_rf.joblib`)
- StockX dataset CSV file

## Database Setup

1. Create a MySQL database named `price_pulse`
2. Run the SQL schema from `database_schema.sql` to create the necessary tables

## Configuration

Update the database credentials in these files:
- `model_monitoring.php`
- `import_sneaker_data.php`

Change these lines:
```php
$host = 'localhost';
$dbname = 'price_pulse';
$username = 'root'; // Update with your MySQL username
$password = ''; // Update with your MySQL password
```

## Data Import

1. Place your `StockX-Data-Contest-2019-3.csv` file in the same directory as the PHP files
2. Run the import script:
```bash
php import_sneaker_data.php
```

## Model Setup

1. Ensure your trained model `stockx_price_predictor_rf.joblib` is in the same directory
2. The `predict_sneaker.py` script will be called automatically by PHP when making predictions

## File Structure

```
Price_Pulse_website/
├── admin-panel.html          # Main admin panel with Model Monitoring tab
├── model_monitoring.php      # PHP backend for metrics and anomalies
├── predict_sneaker.py        # Python script for model inference
├── import_sneaker_data.php   # PHP script to import CSV data
├── database_schema.sql       # MySQL table definitions
├── style.css                 # Updated with monitoring styles
└── [other existing files]
```

## Model Monitoring Features

The Model Monitoring page provides:

1. **RMSE & MAE Calculation**: Compares predicted vs actual sale prices
2. **Accuracy Percentage**: Predictions within 15% of actual price
3. **Predictions Counter**: Tracks daily prediction requests
4. **Average Confidence**: Mean confidence range width
5. **Anomaly Detection**: Flags predictions with >5% deviation
6. **Parameter Management**: Edit Random Forest parameters

## API Endpoints

- `GET model_monitoring.php?action=metrics` - Returns model metrics
- `GET model_monitoring.php?action=anomalies` - Returns detected anomalies
- `POST model_monitoring.php?action=predict` - Makes a prediction and logs it

## Usage

1. Open `admin-panel.html` in your browser
2. Click the "Model Monitoring" tab
3. The page will automatically load real data from your database
4. Use the "Edit Parameters" button to modify model settings

## Troubleshooting

- **No data displayed**: Check database connection and ensure data is imported
- **Prediction errors**: Verify the model file exists and Python is accessible
- **PHP errors**: Check PHP error logs and ensure all required extensions are installed
- **CORS issues**: Ensure PHP files are served from the same domain as the HTML

## Security Notes

- Update database credentials with secure values
- Consider adding authentication to the admin panel
- Validate all user inputs in production
- Use HTTPS in production environments