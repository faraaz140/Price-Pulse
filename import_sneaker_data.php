<?php
// import_sneaker_data.php - Import CSV data into MySQL database

$host = 'localhost';
$dbname = 'price_pulse';
$username = 'root'; // Update with your MySQL username
$password = ''; // Update with your MySQL password

try {
    $pdo = new PDO("mysql:host=$host;dbname=$dbname;charset=utf8", $username, $password);
    $pdo->setAttribute(PDO::ATTR_ERRMODE, PDO::ERRMODE_EXCEPTION);
} catch(PDOException $e) {
    die("Database connection failed: " . $e->getMessage());
}

$csvFile = 'StockX-Data-Contest-2019-3.csv';

if (!file_exists($csvFile)) {
    die("CSV file not found: $csvFile\n");
}

echo "Starting data import...\n";

try {
    // Clear existing data
    $pdo->exec("TRUNCATE TABLE sneakers");

    $handle = fopen($csvFile, 'r');
    if ($handle === false) {
        die("Could not open CSV file\n");
    }

    // Skip header row
    fgetcsv($handle);

    $stmt = $pdo->prepare("
        INSERT INTO sneakers
        (date, brand, sneaker_name, sale_price, retail_price, release_date, shoe_size, buyer_region)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    ");

    $imported = 0;
    $skipped = 0;

    while (($data = fgetcsv($handle)) !== false) {
        // Clean and validate data
        $date = !empty($data[0]) ? date('Y-m-d', strtotime($data[0])) : null;
        $brand = trim($data[1] ?? '');
        $sneakerName = trim($data[2] ?? '');
        $salePrice = !empty($data[3]) ? (float)str_replace(['$', ','], '', $data[3]) : null;
        $retailPrice = !empty($data[4]) ? (float)str_replace(['$', ','], '', $data[4]) : null;
        $releaseDate = !empty($data[5]) ? date('Y-m-d', strtotime($data[5])) : null;
        $shoeSize = !empty($data[6]) ? (float)$data[6] : null;
        $buyerRegion = trim($data[7] ?? '');

        // Skip rows with missing essential data
        if (empty($sneakerName) || $salePrice === null || $retailPrice === null) {
            $skipped++;
            continue;
        }

        try {
            $stmt->execute([
                $date,
                $brand,
                $sneakerName,
                $salePrice,
                $retailPrice,
                $releaseDate,
                $shoeSize,
                $buyerRegion
            ]);
            $imported++;
        } catch(Exception $e) {
            echo "Error importing row: " . $e->getMessage() . "\n";
            $skipped++;
        }
    }

    fclose($handle);

    echo "Import completed!\n";
    echo "Imported: $imported rows\n";
    echo "Skipped: $skipped rows\n";

} catch(Exception $e) {
    echo "Import failed: " . $e->getMessage() . "\n";
}
?>