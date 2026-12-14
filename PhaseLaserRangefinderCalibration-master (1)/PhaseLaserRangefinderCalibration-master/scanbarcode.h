#ifndef SCANBARCODE_H
#define SCANBARCODE_H

#include <QWidget>

namespace Ui {
class ScanBarcode;
}

class ScanBarcode : public QWidget
{
    Q_OBJECT

public:
    explicit ScanBarcode(QWidget *parent = nullptr);
    ~ScanBarcode();

public:
    bool InterfaceState = false;
    bool InterfaceResult = false;

protected:
    void closeEvent(QCloseEvent *event);
    void keyPressEvent(QKeyEvent *event);


signals:
    void sigMachineCode(QList<QString>);

private slots:
    void on_pushButton_clicked();

    void on_pushButton_2_clicked();

    void on_tableWidget_cellChanged(int row, int column);

    void DeleteRow();

private:
    Ui::ScanBarcode *ui;
};

#endif // SCANBARCODE_H
