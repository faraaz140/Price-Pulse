<?php
// model_monitoring.php - PHP backend for Model Monitoring page
header('Content-Type: application/json');
header('Access-Control-Allow-Origin: *');
header('Access-Control-Allow-Methods: GET, POST, OPTIONS');
header('Access-Control-Allow-Headers: Content-Type');

// Database configuration
$host = 'localhost';
$dbname = 'price_pulse';
$username = 'root'; // Update with your MySQL username
$password = ''; // Update with your MySQL password

try {
    $pdo = new PDO("mysql:host=$host;dbname=$dbname;charset=utf8", $username, $password);
    $pdo->setAttribute(PDO::ATTR_ERRMODE, PDO::ERRMODE_EXCEPTION);
} catch(PDOException $e) {
    echo json_encode(['error' => 'Database connection failed: ' . $e->getMessage()]);
    exit;
}

$action = $_GET['action'] ?? 'metrics';

switch($action) {
    case 'metrics':
        getModelMetrics();
        break;
    case 'anomalies':
        getAnomalies();
        break;
    case 'predict':
        makePrediction();
        break;
    default:
        echo json_encode(['error' => 'Invalid action']);
}

function getModelMetrics() {
    global $pdo;

    try {
        // Calculate RMSE and MAE from historical data
        $stmt = $pdo->query("
            SELECT
                SQRT(AVG(POWER(predicted_price - actual_market_price, 2))) as rmse,
                AVG(ABS(predicted_price - actual_market_price)) as mae,
                COUNT(*) as total_predictions
            FROM prediction_logs
            WHERE actual_market_price IS NOT NULL
        ");
        $metrics = $stmt->fetch(PDO::FETCH_ASSOC);

        $rmse = round($metrics['rmse'] ?? 0, 2);
        $mae = round($metrics['mae'] ?? 0, 2);

        // Determine RMSE status
        $rmse_status = 'Within threshold';
        if ($rmse > 50) $rmse_status = 'Above threshold';
        if ($rmse > 100) $rmse_status = 'Critical';

        // Determine MAE status
        $mae_status = 'Well in threshold';
        if ($mae > 30) $mae_status = 'Above threshold';
        if ($mae > 60) $mae_status = 'Critical';

        // Calculate accuracy percentage (predictions within 15% of actual)
        $stmt = $pdo->query("
            SELECT
                COUNT(*) as total,
                SUM(CASE WHEN ABS(predicted_price - actual_market_price) / actual_market_price <= 0.15 THEN 1 ELSE 0 END) as within_15_percent
            FROM prediction_logs
            WHERE actual_market_price IS NOT NULL AND actual_market_price > 0
        ");
        $accuracy = $stmt->fetch(PDO::FETCH_ASSOC);

        $accuracy_percent = 0;
        if ($accuracy['total'] > 0) {
            $accuracy_percent = round(($accuracy['within_15_percent'] / $accuracy['total']) * 100, 1);
        }

        // Determine accuracy status
        $accuracy_status = 'Poor';
        if ($accuracy_percent >= 85) $accuracy_status = 'Excellent';
        elseif ($accuracy_percent >= 70) $accuracy_status = 'Good';

        // Count predictions today
        $stmt = $pdo->prepare("
            SELECT COUNT(*) as predictions_today
            FROM prediction_logs
            WHERE DATE(created_at) = CURDATE()
        ");
        $stmt->execute();
        $today = $stmt->fetch(PDO::FETCH_ASSOC);
        $predictions_today = $today['predictions_today'] ?? 0;

        // Calculate average confidence for today
        $stmt = $pdo->prepare("
            SELECT AVG((confidence_upper - confidence_lower) / predicted_price * 100) as avg_confidence
            FROM prediction_logs
            WHERE DATE(created_at) = CURDATE() AND confidence_upper > confidence_lower
        ");
        $stmt->execute();
        $confidence = $stmt->fetch(PDO::FETCH_ASSOC);
        $avg_confidence = round($confidence['avg_confidence'] ?? 0, 1);

        // Determine confidence status
        $confidence_status = 'Low Confidence';
        if ($avg_confidence <= 20) $confidence_status = 'High Confidence';
        elseif ($avg_confidence <= 40) $confidence_status = 'Medium Confidence';

        echo json_encode([
            'rmse' => $rmse,
            'rmse_status' => $rmse_status,
            'mae' => $mae,
            'mae_status' => $mae_status,
            'accuracy_percent' => $accuracy_percent,
            'accuracy_status' => $accuracy_status,
            'predictions_today' => $predictions_today,
            'avg_confidence' => $avg_confidence,
            'confidence_status' => $confidence_status,
            'last_updated' => date('d/m/Y H:i')
        ]);

    } catch(Exception $e) {
        echo json_encode(['error' => 'Failed to calculate metrics: ' . $e->getMessage()]);
    }
}

function getAnomalies() {
    global $pdo;

    try {
        $stmt = $pdo->prepare("
            SELECT
                sneaker_name,
                predicted_price,
                actual_market_price,
                deviation_percent,
                severity,
                created_at
            FROM prediction_logs
            WHERE deviation_percent > 5
            ORDER BY deviation_percent DESC
            LIMIT 10
        ");
        $stmt->execute();
        $anomalies = $stmt->fetchAll(PDO::FETCH_ASSOC);

        $result = [];
        foreach($anomalies as $anomaly) {
            $result[] = [
                'sneaker_name' => $anomaly['sneaker_name'],
                'predicted_price' => round($anomaly['predicted_price'], 2),
                'market_price' => round($anomaly['actual_market_price'], 2),
                'deviation_percent' => round($anomaly['deviation_percent'], 1),
                'severity' => $anomaly['severity'],
                'detected_at' => date('d/m/Y H:i:s', strtotime($anomaly['created_at']))
            ];
        }

        echo json_encode(['anomalies' => $result]);

    } catch(Exception $e) {
        echo json_encode(['error' => 'Failed to fetch anomalies: ' . $e->getMessage()]);
    }
}

function makePrediction() {
    // Get sneaker name from POST data
    $data = json_decode(file_get_contents('php://input'), true);
    $sneaker_name = $data['sneaker_name'] ?? '';

    if (empty($sneaker_name)) {
        echo json_encode(['error' => 'Sneaker name is required']);
        return;
    }

    // Call Python script to get prediction
    $command = escapeshellcmd("python3 predict_sneaker.py \"$sneaker_name\"");
    $output = shell_exec($command);

    if ($output === null) {
        echo json_encode(['error' => 'Failed to execute prediction script']);
        return;
    }

    $result = json_decode($output, true);
    if ($result === null) {
        echo json_encode(['error' => 'Invalid prediction response']);
        return;
    }

    // Log the prediction
    logPrediction($result, $sneaker_name);

    echo json_encode($result);
}

function logPrediction($prediction_data, $sneaker_name) {
    global $pdo;

    try {
        // Get actual market price from database (most recent sale)
        $stmt = $pdo->prepare("
            SELECT sale_price
            FROM sneakers
            WHERE sneaker_name = ?
            ORDER BY date DESC
            LIMIT 1
        ");
        $stmt->execute([$sneaker_name]);
        $actual = $stmt->fetch(PDO::FETCH_ASSOC);

        $actual_price = $actual['sale_price'] ?? null;
        $deviation_percent = null;
        $severity = null;

        if ($actual_price && $actual_price > 0) {
            $deviation_percent = abs($prediction_data['predicted_price'] - $actual_price) / $actual_price * 100;

            if ($deviation_percent < 7) $severity = 'LOW';
            elseif ($deviation_percent < 10) $severity = 'MEDIUM';
            else $severity = 'HIGH';
        }

        $stmt = $pdo->prepare("
            INSERT INTO prediction_logs
            (sneaker_name, predicted_price, actual_market_price, deviation_percent, severity, confidence_lower, confidence_upper, trend)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ");
        $stmt->execute([
            $sneaker_name,
            $prediction_data['predicted_price'],
            $actual_price,
            $deviation_percent,
            $severity,
            $prediction_data['confidence_lower'],
            $prediction_data['confidence_upper'],
            $prediction_data['trend'] ?? 'stable'
        ]);

    } catch(Exception $e) {
        // Log error but don't fail the prediction
        error_log('Failed to log prediction: ' . $e->getMessage());
    }
}
?>