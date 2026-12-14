#ifndef STARTINTERFACE_H
#define STARTINTERFACE_H

#include <QWidget>
#include "mainwindow.h"

namespace Ui {
class StartInterface;
}

class StartInterface : public QWidget
{
    Q_OBJECT

private:
    MainWindow* p_MainWindow;


public:
    explicit StartInterface(QWidget *parent = nullptr);
    ~StartInterface();

public:
    void ReadData();
    void WriteData();
    QString Password;

private slots:
    void on_PB_OperationInterface_clicked();
    void on_PB_ObtainManagementPermissions_clicked();

private:
    Ui::StartInterface *ui;
};

#endif // STARTINTERFACE_H
