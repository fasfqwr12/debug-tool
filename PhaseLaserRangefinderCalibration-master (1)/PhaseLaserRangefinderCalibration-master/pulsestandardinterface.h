#ifndef PULSESTANDARDINTERFACE_H
#define PULSESTANDARDINTERFACE_H

#include <QWidget>

namespace Ui {
class PulseStandardInterface;
}

class PulseStandardInterface : public QWidget
{
    Q_OBJECT

public:
    void ReadPulse();
    void GetPulse();

public:
    explicit PulseStandardInterface(QWidget *parent = nullptr);
    ~PulseStandardInterface();

private slots:
    void on_PB_Save_clicked();

signals:
    void sigTransferCalibrationLocatioList(QList<QList<int>>);
    void sigTransferTestLocationList(QList<QList<int>>);
    void sigTransferCalibrationPulseList(QList<QList<int>>);
    void sigTransferTestPulseList(QList<QList<int>>);
    void sigTransferErrorStandardList(QList<QList<int>>);
    void sigTransferCalibrationIsAerodynamicList(QList<QList<int>>);
    void sigTransferTestIsAerodynamicList(QList<QList<int>>);

    void sigTransferCalibrationTimeoutList(QList<QList<int>>);
    void sigTransferTestTimeoutList(QList<QList<int>>);

private:
    Ui::PulseStandardInterface *ui;
};

#endif // PULSESTANDARDINTERFACE_H
